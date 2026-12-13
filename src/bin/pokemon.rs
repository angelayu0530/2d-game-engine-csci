use std::{
    fs::File,
    hint::black_box,
    io::{self, Write},
    path::PathBuf,
    time::Instant,
};

use clap::Parser;
use game_engine::{
    alloc::{Allocator, Backend},
    bench::{trace_file, warn_if_debug},
    canvas::Canvas,
    memory::peak_rss_bytes,
    particle::{Particle, ParticleKind, ParticleType},
    pokemon::{
        Config, Frame, Observer, Pokemon, Replay, TRACE_HEADER, benchmark_session,
        render::{HEIGHT, Hud, Renderer, WIDTH},
        replay,
    },
    with_allocator, with_particle_allocator,
};

const CSV_HEADER: &str = "allocator,frames,burst,lifetime,seed,trial,encounters,wins,losses,catches,\
                          level,created,retired,particle_updates,live,peak_live,checksum,\
                          reserved_bytes,sim_ns,peak_rss_bytes,mode,initial_live,setup_ns,\
                          teardown_ns,total_ns,trace_enabled,trail,dt,game_checksum,particles,watch,\
                          particle";

#[derive(Parser)]
#[command(about = "Headless Pokemon-style expedition and allocator benchmark")]
struct Cli {
    #[arg(long, value_enum)]
    allocator: Backend,
    #[arg(long, value_enum, default_value_t = ParticleKind::Standard)]
    particle_type: ParticleKind,
    #[arg(
        long,
        help = "Show measured trials in a window; drawing is excluded from sim_ns"
    )]
    watch: bool,
    #[arg(
        long,
        help = "Maintain this exact live particle target independently of gameplay"
    )]
    particles: Option<usize>,
    #[arg(long, default_value_t = 3600)]
    frames: u32,
    #[arg(long, default_value_t = 1)]
    seed: u64,
    #[arg(long, default_value_t = 32)]
    burst: usize,
    #[arg(long, default_value_t = 64)]
    trail: usize,
    #[arg(long, default_value_t = 1.0 / 60.0)]
    dt: f32,
    #[arg(long, default_value_t = 45, value_parser = clap::value_parser!(u32).range(1..))]
    lifetime: u32,
    #[arg(long, default_value_t = 0)]
    warmups: u32,
    #[arg(long, default_value_t = 1, value_parser = clap::value_parser!(u32).range(1..))]
    trials: u32,
    #[arg(long)]
    trace: Option<PathBuf>,
    #[arg(
        long,
        requires = "trace",
        help = "Also draw every traced turn to an offscreen canvas, as pokemon-window does, and record its time as draw_ns"
    )]
    draw: bool,
    #[arg(long)]
    no_header: bool,
    #[arg(
        long,
        conflicts_with_all = ["frames", "seed", "burst", "lifetime", "trail", "dt"],
        help = "Benchmark an exact recorded player session"
    )]
    replay: Option<PathBuf>,
}

fn main() -> io::Result<()> {
    let cli = Cli::parse();
    warn_if_debug();
    if cli.watch && !cfg!(feature = "window") {
        return Err(io::Error::other("--watch needs the default window feature"));
    }
    if cli.particles == Some(0) {
        return Err(io::Error::other("--particles must be positive"));
    }
    if !cli.dt.is_finite() || cli.dt <= 0.0 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "dt must be finite and positive",
        ));
    }
    let recording = cli
        .replay
        .as_ref()
        .map(|path| Replay::read(File::open(path)?))
        .transpose()?;
    // Check the recording replays with its own particles and load before
    // --particle-type or --particles changes them.
    let expected_game = recording
        .as_ref()
        .map(|r| with_allocator!(cli.allocator, game_checksum(r)))
        .transpose()?;
    with_particle_allocator!(
        cli.particle_type,
        cli.allocator,
        benchmark(&cli, recording.as_ref(), expected_game)
    )
}

fn game_checksum<A: Allocator>(recording: &Replay) -> io::Result<u64> {
    replay::<A>(recording, None).map(|o| o.game_checksum)
}

fn benchmark<A: Allocator>(
    cli: &Cli,
    recording: Option<&Replay>,
    expected_game: Option<u64>,
) -> io::Result<()> {
    let (cfg, steps) = if let Some(recording) = recording {
        (recording.config()?, recording.actions.len())
    } else {
        (
            Config {
                trail: cli.trail,
                dt: cli.dt,
                seed: cli.seed,
                burst: cli.burst,
                lifetime: cli.lifetime,
            },
            cli.frames as usize,
        )
    };
    let mode = if recording.is_some() {
        "pokemon-replay"
    } else {
        "pokemon-auto"
    };
    let once = |observe: Observer<'_, A>| {
        benchmark_session::<A>(cfg, cli.frames, recording, cli.particles, observe)
    };
    let mut drawing = cli
        .draw
        .then(|| (Renderer::new(), Canvas::new(WIDTH, HEIGHT)));
    let hud = Hud::default();
    let mut trace = trace_file(cli.trace.as_deref(), TRACE_HEADER)?;
    for _ in 0..cli.warmups {
        black_box(once(None)?);
    }
    if !cli.no_header {
        println!("{CSV_HEADER}");
    }
    #[cfg(feature = "window")]
    let mut preview = if cli.watch {
        let title = format!("Pokemon bench [{}]", A::NAME);
        let window =
            game_engine::bench::Preview::open(title, WIDTH, HEIGHT).map_err(io::Error::other)?;
        Some((window, Renderer::new()))
    } else {
        None
    };
    let mut samples = Vec::<Frame>::new();
    for trial in 0..cli.trials {
        samples.clear();
        let tracing = trace.is_some();
        if tracing {
            samples.reserve(steps);
        }
        let mut observe = |game: &Pokemon<A>, mut frame: Frame| {
            if let Some((renderer, canvas)) = &mut drawing {
                let start = Instant::now();
                renderer.draw(game, &hud, canvas);
                frame.draw = start.elapsed();
                black_box(&mut *canvas);
            }
            if tracing {
                samples.push(frame);
            }
            #[cfg(feature = "window")]
            if let Some((window, renderer)) = &mut preview {
                let step = frame.index as usize + 1;
                window.show(trial, step, steps, game.live_particles(), |canvas| {
                    renderer.draw(game, &hud, canvas);
                });
            }
        };
        let result = once(if tracing || cli.watch {
            Some(&mut observe)
        } else {
            None
        })?;
        if expected_game.is_some_and(|expected| expected != result.game_checksum) {
            return Err(io::Error::other(
                "Replay gameplay diverged from the recording",
            ));
        }
        // Other particle types change the effects, so only the gameplay can match.
        if cli.particles.is_none()
            && A::Object::NAME == Particle::NAME
            && recording.is_some_and(|r| r.checksum != result.checksum)
        {
            return Err(io::Error::other("Replay full checksum mismatch"));
        }
        println!(
            "{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}",
            A::NAME,
            steps,
            cfg.burst,
            cfg.lifetime,
            cfg.seed,
            trial,
            result.state.encounters,
            result.state.wins,
            result.state.losses,
            result.state.catches,
            result.state.starter.level,
            result.created,
            result.retired,
            result.particle_updates,
            result.live,
            result.peak_live,
            result.checksum,
            result.reserved_bytes,
            result.elapsed.as_nanos(),
            peak_rss_bytes(),
            mode,
            result.initial_live,
            result.setup.as_nanos(),
            result.teardown.as_nanos(),
            (result.setup + result.elapsed + result.teardown).as_nanos(),
            trace.is_some(),
            cfg.trail,
            cfg.dt,
            result.game_checksum,
            cli.particles.map_or(String::new(), |n| n.to_string()),
            cli.watch,
            A::Object::NAME
        );
        if let Some(out) = &mut trace {
            for frame in &samples {
                frame.write_csv(out, mode, A::NAME, trial)?;
            }
        }
    }
    if let Some(out) = &mut trace {
        out.flush()?;
    }
    Ok(())
}
