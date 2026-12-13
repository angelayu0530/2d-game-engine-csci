use std::{
    fs::File,
    hint::black_box,
    io::{self, BufReader, Write},
    path::PathBuf,
    time::Instant,
};

use clap::Parser;
use game_engine::{
    alloc::{Allocator, Backend},
    bench::{trace_file, warn_if_debug},
    canvas::Canvas,
    fight::{
        Fight, FightConfig, Frame, HEIGHT, Input, Replay, TRACE_HEADER, WIDTH, render::Renderer,
        run,
    },
    memory::peak_rss_bytes,
    particle::{ParticleKind, ParticleType},
    with_particle_allocator,
};

const CSV_HEADER: &str = "allocator,particles,frames,trial,knight_hp,boss_hp,victories,defeats,\
                          game_checksum,created,retired,particle_updates,live,peak_live,checksum,\
                          reserved_bytes,setup_ns,sim_ns,teardown_ns,total_ns,peak_rss_bytes,particle";

#[derive(Debug, Parser)]
#[command(about = "Replay a recorded boss fight through one allocator, headless or in a window")]
struct Cli {
    #[arg(long, value_enum)]
    allocator: Backend,
    #[arg(long, value_enum, default_value_t = ParticleKind::Standard)]
    particle_type: ParticleKind,
    #[arg(long, help = "Fight recorded with `fight-window --record`")]
    replay: PathBuf,
    #[arg(
        long,
        help = "Live particle target to replay at; defaults to the recording's. Gameplay is identical at every target"
    )]
    particles: Option<usize>,
    #[arg(
        long,
        default_value_t = 100,
        value_parser = clap::value_parser!(u32).range(1..),
        help = "Scale every particle lifetime to this percentage. Gameplay is identical at every value"
    )]
    life_percent: u32,
    #[arg(long, help = "Replay only the first N recorded steps")]
    frames: Option<usize>,
    #[arg(long, default_value_t = 0)]
    warmups: u32,
    #[arg(long, default_value_t = 1)]
    trials: u32,
    #[arg(long)]
    no_header: bool,
    #[arg(
        long,
        help = "Write one CSV row per step of every measured trial here, for scripts/plot.py"
    )]
    trace: Option<PathBuf>,
    #[arg(
        long,
        requires = "trace",
        help = "Also draw every traced step to an offscreen canvas, as fight-window does, and record its time as draw_ns"
    )]
    draw: bool,
    #[arg(
        long,
        help = "Show each measured trial in a window as it runs (needs the default `window` feature). \
                Drawing is excluded from sim_ns, which becomes the sum of per-step times"
    )]
    watch: bool,
}

fn main() -> io::Result<()> {
    let cli = Cli::parse();
    warn_if_debug();
    if cli.watch && !cfg!(feature = "window") {
        return Err(io::Error::other(
            "--watch needs a build with the default `window` feature",
        ));
    }
    let recorded = Replay::read(BufReader::new(File::open(&cli.replay)?))?;
    with_particle_allocator!(cli.particle_type, cli.allocator, bench(&cli, &recorded))
}

fn bench<A: Allocator>(cli: &Cli, recorded: &Replay) -> io::Result<()> {
    let cfg = FightConfig {
        particles: cli.particles.unwrap_or(recorded.cfg.particles),
        life_percent: cli.life_percent,
        ..recorded.cfg
    };
    let frames = cli
        .frames
        .unwrap_or(recorded.inputs.len())
        .min(recorded.inputs.len());
    let inputs: &[Input] = &recorded.inputs[..frames];
    let complete = frames == recorded.inputs.len();

    let mut trace_out = trace_file(cli.trace.as_deref(), TRACE_HEADER)?;
    let mut trace_buf: Vec<Frame> =
        Vec::with_capacity(if trace_out.is_some() { frames } else { 0 });

    for _ in 0..cli.warmups {
        black_box(run::<A>(&cfg, inputs, None));
    }
    if !cli.no_header {
        println!("{CSV_HEADER}");
    }
    #[cfg(feature = "window")]
    let mut preview = if cli.watch {
        let title = format!("Boss Fight bench [{}] {} particles", A::NAME, cfg.particles);
        let window = game_engine::bench::Preview::open(title, WIDTH as usize, HEIGHT as usize)
            .map_err(io::Error::other)?;
        Some((window, Renderer::new()))
    } else {
        None
    };
    let tracing = trace_out.is_some();
    let mut drawing = cli.draw.then(|| {
        (
            Renderer::new(),
            Canvas::new(WIDTH as usize, HEIGHT as usize),
        )
    });
    for trial in 0..cli.trials {
        trace_buf.clear();
        let mut observe = |fight: &Fight<A>, mut frame: Frame| {
            if let Some((renderer, canvas)) = &mut drawing {
                let start = Instant::now();
                renderer.draw(fight, canvas);
                frame.draw = start.elapsed();
                black_box(&mut *canvas);
            }
            if tracing {
                trace_buf.push(frame);
            }
            #[cfg(feature = "window")]
            if let Some((window, renderer)) = &mut preview {
                let step = frame.index as usize + 1;
                window.show(trial, step, frames, fight.live_particles(), |canvas| {
                    renderer.draw(fight, canvas);
                });
            }
        };
        let result = if tracing || cli.watch {
            run::<A>(&cfg, inputs, Some(&mut observe))
        } else {
            run::<A>(&cfg, inputs, None)
        };
        if complete && result.game_checksum != recorded.game_checksum {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                format!(
                    "replay diverged from the recording: gameplay checksum {} != recorded {}",
                    result.game_checksum, recorded.game_checksum
                ),
            ));
        }
        let total = result.setup + result.sim + result.teardown;
        println!(
            "{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}",
            A::NAME,
            cfg.particles,
            frames,
            trial,
            result.knight_hp,
            result.boss_hp,
            result.victories,
            result.defeats,
            result.game_checksum,
            result.created,
            result.retired,
            result.particle_updates,
            result.live,
            result.peak_live,
            result.checksum,
            result.peak_reserved_bytes,
            result.setup.as_nanos(),
            result.sim.as_nanos(),
            result.teardown.as_nanos(),
            total.as_nanos(),
            peak_rss_bytes(),
            A::Object::NAME,
        );
        if let Some(out) = &mut trace_out {
            for frame in &trace_buf {
                frame.write_csv(out, A::NAME, cfg.particles, trial)?;
            }
        }
    }
    if let Some(mut out) = trace_out {
        out.flush()?;
    }
    Ok(())
}
