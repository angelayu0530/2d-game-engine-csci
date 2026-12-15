# Memory allocation strategies in a 2D game engine

Angela Yu, Tahmid Ahmed. CSCI final project, Hunter College.

Games create and destroy a lot of short-lived objects every frame: sparks,
smoke, trails. We built a small 2D engine in Rust to measure how three ways of
allocating those particles compare:

- **heap**: every particle gets its own allocation and is freed on its own.
- **pool**: fixed-size slots, reused through a free list.
- **arena**: particles are bump-allocated into large blocks, and a block is
  freed all at once when nothing in it is alive.

The question: does reusing memory (pool or arena) beat plain `new`/`delete`,
and how much memory does it cost? Allocators are rarely compared on real game
workloads, so we test four workloads at 10K to 10M particles: a synthetic
benchmark plus three small games we wrote for this (Pong, a Pokémon-style
adventure, and a boss fight).

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation and setup](#installation-and-setup)
- [Quick start](#quick-start)
- [Key results](#key-results)
- [How we measure](#how-we-measure)
- [Charts](#charts)
- [Playing the games](#playing-the-games)
- [Reproducing the paper and slides](#reproducing-the-paper-and-slides)
- [Writing another game](#writing-another-game)
- [Layout](#layout)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [License and credits](#license-and-credits)

## Features

- Three interchangeable allocators (heap, pool, arena) behind one `Allocator`
  trait, so the only thing that changes between runs is the allocator.
- Four particle types, from an 8 B spark to a 128 B debris particle, and a
  sweep over particle lifetime.
- Four workloads: a controlled basic benchmark, plus Pong, a Pokémon-style
  adventure, and a boss fight, all playable in a window.
- Record and replay: play a game once, then replay the exact same inputs
  headlessly on every allocator, at any particle count. A checksum rejects any
  run where the allocators disagree.
- Per-frame traces (update time, draw time, resident memory, page faults) and a
  chart pipeline that turns them into the figures in our paper and slides.
- A small software-rendered engine: window and fixed-timestep loop, canvas
  with rectangles and a bitmap font, and PNG sprite sheets. Another game
  takes one trait implementation (see [Writing another game](#writing-another-game)).

## Requirements

| What | Version | Used for |
|---|---|---|
| Rust (with Cargo) | 1.85 or newer (the crate uses edition 2024) | building everything |
| Python | 3.9 or newer | the benchmark and chart scripts |
| matplotlib | any recent version | drawing charts |
| ffmpeg | any recent version, optional | `fight-window --video` only |
| A display | optional | the three playable windows (`play`, `pokemon-window`, `fight-window`) |

We developed and ran every result on one machine, an Apple M5 Pro running
macOS. CI builds and tests on Ubuntu. Memory measurements use the operating
system's resident-memory and page-fault counters, which both macOS and Linux
provide. The `--video` option also uses macOS VideoToolbox. Windows is not
tested.

Rust dependencies (installed by Cargo, nothing to do by hand):

| Crate | Why |
|---|---|
| `clap` | command-line parsing |
| `libc` | reading memory and page-fault counters |
| `png` | loading sprite sheets |
| `minifb` | the window, behind the default `window` feature |

## Installation and setup

```sh
# 1. Install Rust if you don't have it: https://rustup.rs
rustup update stable

# 2. Get the code
git clone https://github.com/angelayu0530/2d-game-engine-csci.git
cd 2d-game-engine-csci

# 3. Build, and check that everything passes
cargo build --release
cargo test

# 4. Python packages, only needed for charts
python3 -m pip install matplotlib
```

Always benchmark the release build (`--release`). The debug build is many times
slower and its numbers mean nothing. `cargo build --no-default-features` builds
without the window, which drops the three playable binaries and the minifb
dependency (useful on a machine with no display).

## Quick start

After [setup](#installation-and-setup):

```sh
# One allocator, one particle count: prints CSV rows
cargo run --release -- --allocator pool --count 1000000 --trials 10
cargo run --release -- --allocator pool --particle-type debris --count 1000000

# Everything: every allocator, every game, charts in results/charts/
python3 scripts/bench.py
```

The default counts are 0, 10K, 100K, and 1M, for every particle type. 5M takes
much longer:

```sh
python3 scripts/bench.py --no-summary --counts 10000 100000 1000000 5000000 --trace-runs 5
```

## Key results

Median of five runs at 5M live particles, on the machine above. FPS is the
typical (median) frame rate; memory is the whole process's resident memory.

| Game | FPS heap / pool / arena | Memory heap / pool / arena |
|---|---|---|
| Pong | 35 / 35 / 38 | 217 / 136 / 556 MB |
| Pokémon | 44 / 47 / 51 | 213 / 214 / 538 MB |
| Boss fight | 12 / 73 / 90 | 486 / 577 / 719 MB |

- **Arena is the fastest allocator in every game.** In the boss fight it
  reaches 90 FPS against 73 for pool and 12 for heap, and its slowest frames
  are better too (1%-low 57 FPS against 34 for pool).
- **Speed costs memory.** In Pong, arena uses about four times pool's memory
  for three more FPS. In the boss fight, its extra 142 MB over pool buys 17 FPS.
- **In Pong and Pokémon, drawing takes most of the frame**, and it is the same
  code for every allocator, so the totals barely move. In the boss fight, heap
  spends 77 ms per frame (35 updating, 42 drawing) against arena's 12 ms. We
  think scattered particles make the CPU cache miss, but we did not measure it.
- **Short lifetimes are expensive for arena.** At a quarter of the default
  lifetime, arena holds 2.1 GB in Pong and 1.95 GB in Pokémon, while heap and
  pool stay near 200 MB. The boss fight stays under 750 MB at every lifetime
  because it frees particles in 16-step generations.
- **Particle size**: arena stays fastest at every size, but with 128 B debris
  it uses 3.3 GB in Pong.
- **With no particles, all three allocators tie**, as expected.
- **Recommendation**: arena for the boss fight, pool for Pong and Pokémon.

Run-to-run variation is small: typical FPS varies by at most 3.3% across the
five runs at the default lifetime. Limits: one machine, one thread, fixed-size
particles, and no direct measurement of cache misses or fragmentation. The
`results/` folder is gitignored, so the CSVs and charts are not in the
repository. [Reproducing the paper and slides](#reproducing-the-paper-and-slides)
rebuilds all of them.

## How we measure

All four workloads store their particles through the same `Allocator` trait,
so the only thing that changes between runs is the allocator (and, when we ask
for it, the particle type).

- **One process per run.** Peak RSS is a per-process high-water mark, so each
  allocator runs in a fresh process, and the order changes between runs.
- **Same work, checked.** Every run reports a checksum of the final particle
  state. The scripts refuse results where allocators disagree.
- **Release build, single thread, same machine.**
- **Timing covers the simulation only.** Writing traces, drawing to a
  window, and computing checksums happen outside the timed sections.

### The basic workload

`src/workload.rs` is the controlled experiment. It reserves storage, spawns N
particles, updates them all for a fixed number of steps, then retires them all
and reclaims the memory. Each phase is timed separately.

### The games

The games use particles the way a real game does: continuous trails, bursts on
events, and particles dying at different times. Gameplay never reads particle
state, so the same match plays out identically on every allocator and at every
particle count.

| game      | what drives the particles at count N |
|-----------|--------------------------------------|
| `basic`   | the basic workload: spawn N, update, tear down |
| `pong`    | CPU vs CPU; a ball trail plus bursts on bounces and points, about N alive |
| `pokemon` | automated play; a trail plus a burst on nearly every turn, about N alive |
| `fight`   | a recorded boss fight; embers keep the room at N, and shots, hits, and heals add bursts |

In the games, a frame's time includes drawing it to an offscreen canvas with
the same code the window uses. The basic workload has no renderer.

### Particle types

The allocators are generic over what they store, so every benchmark takes
`--particle-type` (and `scripts/bench.py --particle-types`, which runs all four
by default):

| type       | size  | what it does |
|------------|-------|--------------|
| `spark`    | 8 B   | `u16` fixed-point position that wraps the world, `i8` velocity; integer-only update |
| `standard` | 20 B  | `f32` position and velocity with gravity; what the playable games use |
| `smoke`    | 48 B  | adds radius, growth, rotation, spin, drag, colour, and age; drifts up and fades |
| `debris`   | 128 B | adds angle, spin, restitution, bounce count, and an 11-point trail; bounces off the floor |

A game emits the same effects for every type, so gameplay, scores, and
particle counts match across types; only the particle state differs. The
windowed games always use `standard`. Pokémon saves store effects as standard
particles, so loading one with another type keeps only position, velocity,
and lifetime.

### Particle lifetime

`--lifetimes` sweeps how long particles live, as multiples of each game's
default, while keeping the same target number alive:

```sh
python3 scripts/bench.py --no-summary --no-traces --counts 1000000 --lifetimes 0.25 0.5 1 2 4
```

Shorter lifetimes mean more particles created and freed every frame, which is
where the allocators differ most. Pong and Pokémon take `--lifetime` in steps
(default 45); the boss fight takes `--life-percent`, which scales all of its
effect lifetimes (embers live 40–120 steps by default). The basic workload is
left out, since its particles all live until teardown.

Pong clears its particles on every point and Pokémon after every battle, so
with long lifetimes they rarely reach the target before being cleared. The
charts print the actual average live count under each lifetime. The boss fight
tops up every step, so it holds the target at every lifetime.

### Zero particles

Count 0 runs Pong, Pokémon, and the boss fight with no particles at all. That
is the cost of the game itself, the baseline every other count adds particle
cost to. The allocators reserve nothing there, so they should tie. The basic
workload has nothing left at 0 and skips it.

## Charts

`scripts/bench.py` writes one image per chart into `results/charts/`, sized
for a slide.

Per-frame charts, for every count and game (`<count>/<metric>-<game>.png`;
other particle types go in `<count>/<type>/`):

- `fps`: frames per second, rolling median. The legend gives average and 1%-low FPS.
- `low-fps`: rolling minimum, so allocation stalls show up as dips.
- `reserved`: memory the allocator has reserved.
- `rss`: the process's current resident memory.

Comparison charts from `scripts/compare.py`, for counts of 1M and up:

- `<count>/boxplot-<game>.png`: spread of frame times.
- `<count>/memory-<game>.png`: reserved and RSS bytes per particle.
- `<count>/faults-<game>.png`: page faults during the run.
- `<count>/breakdown-<game>.png`: frame time split into update and drawing.
- `<count>/types-fps-<game>.png` and `types-rss-<game>.png`: typical FPS and
  median RSS for each particle type.
- `scorecard-<count>[-<type>].png`: the winning allocator per game for typical
  FPS, 1%-low FPS, and median RSS. A lead under 5% counts as a tie.

These use the standard particle unless the name says otherwise.

A lifetime sweep adds `<count>/lifetime-fps-<game>.png` and
`lifetime-rss-<game>.png`: typical FPS and median RSS against particle
lifetime, one line per allocator.

The basic-workload summary adds `bench-runtime-<type>.png` and
`bench-memory-<type>.png` against object count, and `bench-object-bytes.png`:
how much process memory one more object costs, for each type and allocator.

To redraw without rerunning anything:

```sh
python3 scripts/compare.py
python3 scripts/plot.py --frame-metrics --csv results/traces/1M/*.csv --out-dir results/charts/1M --prefix ""
```

## Playing the games

All three need the default `window` feature. Each one takes
`--allocator heap|pool|arena`, and Esc quits.

### Pong

```sh
cargo run --release --bin play -- --record results/match.pongrec
cargo run --release --bin pong -- --allocator arena --replay results/match.pongrec --trials 10
```

W/S or the arrow keys move the left paddle. `--two-player` puts the right
paddle on Up/Down instead of the computer. The match ends at 11 points
(`--to`). `--record` saves your inputs, and `pong --replay` replays the same
match headlessly on any allocator. Without `--replay`, `pong` plays the
computer against itself.

### Pokémon-style adventure

```sh
cargo run --release --bin pokemon-window
cargo run --release --bin pokemon-window -- --record results/session.pokemonrec
python3 scripts/bench_pokemon.py --replay results/session.pokemonrec --trials 10
```

Walk with the arrows or WASD. Tall grass starts random encounters. In battle,
pick Fight, Catch, Pokemon, or Run with the arrows and confirm with Enter,
Space, or Z. H heals you at the center. Progress is saved to `pokemon.save`
when you quit (`--new` starts over, `--no-save` turns saving off).

`scripts/test_pokemon.py` runs the Pokémon tests and a benchmark sweep in one
go. Its `--preset scaling` and `--preset full` options go up to 10M particles.

### Boss fight

```sh
cargo run --release --bin fight-window -- --record results/fight.fightrec
cargo run --release --bin fight-window -- --replay results/fight.fightrec --particles 1000000
python3 scripts/bench_fight.py --replay results/fight.fightrec --frames 600 --trace
```

A knight with a bow fights a demon with 40 hearts. WASD or the arrows move,
Space shoots (hold to keep firing), H drinks a potion, F sprays particles, and
R restarts. The boss gets more aggressive as it loses hearts.

`--particles N` sets how many live particles the room is kept at (default
10,000). A replay works at any particle count; heavy loads play back in slow
motion rather than skipping steps. `--video out.mp4` renders a replay to video
with ffmpeg instead of opening a window.

An arena can only free a block once everything in it is dead, and a room full
of embers is never empty. So the fight groups particles into generations by
spawn time (16 steps each), and each generation gets its own allocator. A
generation is reclaimed once its last particle dies. All three allocators use
the same generations.

A recording is included at `results/fight.fightrec`, and `scripts/bench.py`
uses it.

## Writing another game

`game_engine::window` has no game-specific code. Implement `Game` and pass it
to `window::run`:

```rust
use game_engine::{canvas::Canvas, window::{self, Controls, Game, Key, WindowConfig}};

struct Square { x: f32 }

impl Game for Square {
    fn update(&mut self, controls: &Controls, dt: f32) {
        self.x += controls.axis(&[Key::Left], &[Key::Right]) * 200.0 * dt;
    }
    fn draw(&self, canvas: &mut Canvas) {
        canvas.clear(0x000000);
        canvas.fill_rect(self.x, 100.0, 32.0, 32.0, 0xFFFFFF);
    }
}

fn main() -> Result<(), window::Error> {
    let config = WindowConfig { title: "square".into(), ..WindowConfig::default() };
    window::run(&config, &mut Square { x: 0.0 })
}
```

`update` runs at a fixed timestep and `draw` once per frame. minifb is used
only inside `src/window/`, so swapping the window backend doesn't touch game
code.

## Reproducing the paper and slides

Every number and figure comes from the commands below. You need a release
build and matplotlib. The first sweep takes a while and the second takes about
1 to 2 hours; the traces land in `results/traces/` (gitignored).

```sh
# Lifetime sweep at 5M particles: the cross-game and lifetime charts (paper Figs. 3-9)
python3 scripts/bench.py --no-summary --no-traces --lifetimes 0.25 0.5 1 2 4 --lifetime-count 5000000 --trace-runs 5

# Zero particles and particle types (paper Figs. 10-14)
python3 scripts/bench.py --no-summary --counts 0 5000000 --games pong pokemon fight --trace-runs 5

# Charts
python3 scripts/paper_charts.py      # results/charts/paper/
python3 scripts/paper_boxplot.py     # results/charts/paper/frame-time-spread.{pdf,png}
python3 scripts/final_charts.py      # slide-style charts, results/charts/final/
python3 scripts/deck_extra_charts.py # extra slide charts, results/charts/final/
python3 scripts/compare.py           # per-game comparison charts and scorecards
```

Figures 3 to 9 come from the lifetime sweep (`results/traces/lifetime/5M/`) and
Figures 11 to 14 from the second set of 5M runs (`results/traces/5M/`).

## Layout

```
src/alloc/          the Allocator trait and the heap, pool, and arena allocators
src/particle.rs     the ParticleType trait and the spark, standard, smoke, and debris particles
src/workload.rs     the basic workload
src/memory.rs       peak RSS, current RSS, and page faults
src/bench.rs        helpers shared by the benchmark binaries
src/canvas.rs       software framebuffer with rects and a 3x5 font
src/sprite.rs       PNG sprite sheets
src/window/         window, input, and fixed-timestep loop (minifb)
src/pong/           Pong: simulation, computer player, rendering, replays, traces
src/pokemon/        Pokémon: gameplay, saves, replays, rendering
src/fight/          boss fight: gameplay, effect generations, rendering, replays
src/main.rs         basic-workload benchmark CLI
src/bin/            pong, pokemon, fight (headless benchmarks) and play,
                    pokemon-window, fight-window (playable)
assets/             sprite sheets for the games
scripts/            bench.py, compare.py, plot.py, the per-game benchmark scripts,
                    and the paper and slide chart scripts
tests/              CLI tests and chart tests
docs/               handoff notes and the presentation script
results/            recordings (tracked); traces, CSVs, and charts (generated, gitignored)
.github/workflows/  CI
```

## Development

We worked on short-lived branches and merged each through a pull request into
`main` (see the commit and pull request history). CI runs on every pull
request and every push to `main`:

1. `cargo fmt --all -- --check`
2. `cargo clippy --all-targets --all-features -- -D warnings`
3. `cargo test --all-targets --all-features`
4. `python3 -m unittest discover -s tests -p 'test_*.py'` (the chart tests)

Run the same checks before opening a pull request. The Python tests need
matplotlib.

Who built what: Angela set up the repository, CI, and the initial allocator
structure, built the Pokémon game (gameplay, saves, replay, window, and
autoplay) and the headless Pong, and wrote the benchmarking and charting
pipeline, including the particle lifetime sweep. Tahmid wrote the current
allocator code, the window and canvas, playable Pong with the computer
opponent, the boss fight, the particle types, and the changes that make every
game run under the same benchmark conditions.

## Troubleshooting

- **`edition2024` is not stable / unknown edition**: your Rust is too old. Run
  `rustup update stable` (1.85 or newer).
- **The playable binaries are missing, or the window fails to open**: they need
  the default `window` feature and a display. Over SSH or in CI, use the
  headless binaries (`pong`, `pokemon`, `fight`) and `--no-default-features`.
- **`ModuleNotFoundError: matplotlib`**: run `python3 -m pip install matplotlib`.
- **A script says allocators disagree**: the checksums differ, which means a
  run was not identical. Don't use those numbers; rerun, and open an issue if
  it repeats.
- **Numbers look slow or noisy**: make sure you used `--release`, that nothing
  else heavy was running, and that you let the machine cool between long runs.
  Results should be compared on one machine only.
- **Missing `results/` charts or traces**: they are generated, not committed.
  Rerun the benchmarks above.
- **`--video` fails**: it needs `ffmpeg` on your `PATH`, and it uses macOS
  VideoToolbox, so it works on macOS only.

## License and credits

Released under the MIT license (see [LICENSE](LICENSE)).

Knight, boss, and room sprites are from Kenney's
[Tiny Dungeon](https://kenney.nl) pack (CC0). The bow and the Pokémon sprites
are our own.
