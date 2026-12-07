# Memory allocation strategies in a 2D game engine

Angela Yu, Tahmid Ahmed

A controlled comparison of three allocation strategies for short-lived,
fixed-size game objects (particles) in a single-threaded 2D engine. The
engine repeatedly creates, updates, and destroys particles. We test whether
reusing memory improves speed without excessive memory cost, from 10K to 5M
objects.

## Research question

Does memory reuse (pool or arena) beat individual `new`/`delete` for
fixed-size particles, and at what peak-memory cost?

## Layout

```
Cargo.toml              package manifest; release profile used for all measurements
src/lib.rs              allocators, workload, and peak RSS
src/main.rs             benchmark CLI: one allocator per process, CSV rows on stdout
src/particle.rs         fixed-size Particle (pos, vel, lifetime) used by every game, plus Spark, Smoke, and Debris for the basic workload; ParticleType trait
src/alloc/mod.rs        Allocator<T> trait (T defaults to Particle), Backend (CLI --allocator) and with_allocator! dispatch
src/alloc/heap.rs       baseline: one allocation per object, freed individually
src/alloc/pool.rs       fixed-size pool: preallocated slots + free list
src/alloc/arena.rs      linear arena: bump cursor through blocks, reclaim all at once
src/workload.rs         the fixed test loop and per-phase timing
src/memory.rs           peak RSS measurement
src/canvas.rs           software framebuffer: rects, pixels, and 3x5 text
src/sprite.rs           PNG sprite sheet: tiles drawn rotated, mirrored, scaled, or tinted
src/window/mod.rs       WindowConfig, Game trait, run loop, fixed-step clock (minifb, `window` feature)
src/window/input.rs     backend-neutral Key/MouseButton and per-update Controls snapshot
src/pong/mod.rs         deterministic Pong sim and CPU-vs-CPU match runner
src/pong/cpu.rs         computer opponent: Cpu + CpuConfig, seeded aim variance
src/pong/render.rs      draws a Pong state onto a Canvas
src/pong/replay.rs      match recording format and replay runner
src/pong/trace.rs       per-frame timing/memory sample (Frame) and its CSV row
src/bin/play.rs         playable Pong in a window; records the match with --record
src/bin/pong.rs         headless Pong benchmark: CPU vs. CPU or a recorded match
src/fight/mod.rs        one-room boss fight: archer knight, boss AI, arrows and bolts, effect bursts
src/fight/effects.rs    effect particles in per-epoch generations, each with its own allocator
src/fight/render.rs     draws a fight with the Tiny Dungeon sprites
src/fight/replay.rs     fight recording format (run-length encoded inputs)
src/fight/trace.rs      per-step timing/memory sample and its CSV row
src/bin/fight-window.rs playable boss fight in a window; records it with --record
src/bin/fight.rs        headless boss fight benchmark: replays a recording at any particle load
assets/tiny-dungeon/    Kenney's Tiny Dungeon sprite sheet (CC0) and its license
assets/bow.png          16x16 bow (straight + 45°) in the Tiny Dungeon palette, made for this project
results/                CSV output and plots (gitignored except this folder)
scripts/bench.py        basic-workload summary per allocator and count, then per-frame traces of every game, charted as a games x metrics grid per count
scripts/compare.py      percentile, box, bar, and memory charts plus a winner scorecard from the traces
scripts/bench_fight.py  replays one recorded fight on every allocator at 1k..10M particles
scripts/plot.py         plots bench.csv or a game summary vs. object count, or --trace CSVs vs. frame (--grid: games x metrics)
```

## Workload

Every backend runs the same loop:

1. Reserve storage / initialize.
2. Spawn the same objects.
3. Run fixed-step updates.
4. Destroy objects and reclaim.

Identical object construction, update logic, lifetimes, and completed work
for every allocator. Final-state checksums are compared across backends
before any timing is trusted. Arena resets happen only once all objects are
dead.

## Experiment controls

- Object counts: 10K, 100K, 1M, 5M (intermediate counts to be decided).
- Single-threaded, same machine, release build, same workload.
- Initial settings: 2 warmups, 10 measured trials, 100 updates per batch.
- Record failures and peak memory at high object counts.

## Measurements

- Total runtime, including setup and teardown.
- Allocation and deallocation time, separate from update time.
- Object throughput: completed object updates per second.
- Peak memory: process peak RSS, plus reserved vs. live-object storage.

Report medians and run-to-run spread. Plot runtime and memory against
object count.

## Build and run

```sh
cargo build --release
cargo test

cargo run --release -- --allocator pool --count 1000000 --trials 10
cargo run --release -- --allocator pool --particle-type debris --count 1000000
cargo run --release -- --help

python3 scripts/bench.py --runs 5 --counts 0 10000 100000 1000000
```

Peak RSS is a per-process high-water mark, so each allocator runs in its own
process. `scripts/bench.py` fails if final-state checksums differ between
allocators at the same count and particle type.

### Particle types

The allocators are generic over the object they store, so the basic workload
and every game (`game-engine`, `pong`, `pokemon`, and `fight`) can run on
objects of different size and update cost: `--particle-type`, and
`scripts/bench.py --particle-types`, default all four. The windowed binaries
(`play`, `pokemon-window`, `fight-window`) always use `standard`.

A game emits the same effects for every type: the same position, velocity,
and lifetime, with the type's other fields filled in from a seed. What
happens after that is the type's own update, so gameplay is identical across
types (`game_checksum`, scores, and particle counts match) while the particle
state and checksums differ. A Pokémon save stores effects as standard
particles, so a save or recording made with another type restores only their
position, velocity, and lifetime. `pokemon --replay` checks the recording's
gameplay with the standard particle first; with another type, only the
gameplay can match the recording.

| type       | size  | fields and update                                                                                    |
|------------|-------|------------------------------------------------------------------------------------------------------|
| `spark`    | 8 B   | `u16` fixed-point position that wraps the world, `i8` velocity per step; integer-only, ignores `dt`  |
| `standard` | 20 B  | `Particle`: `f32` position and velocity, gravity                                                      |
| `smoke`    | 48 B  | adds radius, growth, rotation, spin, drag, RGBA, age; drag, buoyancy, growth, spin, and alpha fade     |
| `debris`   | 128 B | adds angle, spin, restitution, bounce count, an 11-point trail ring; bounces off y = 0, writes one trail slot per update |

The summary writes every type into `results/bench.csv` (columns `particle` and
`particle_bytes`) and draws one chart per type, `results/bench-<type>.svg`,
plus two bar charts that compare the types:

- `results/bench-phases-<count>.svg`: median spawn (allocate), update, and
  teardown (free) time per type and allocator at the largest count.
- `results/bench-object-bytes.svg`: process memory one more object costs,
  (peak RSS at the largest count − at the smallest) / the difference in
  objects, next to the object's own size. It includes the handle array (8 B
  per object for heap and arena, 4 B for pool).

The traces run every game once per type. Trace files and modes of the standard
type keep their names (`pong-heap.csv`); other types add the type
(`pong-smoke-heap.csv`, `basic-smoke-heap.csv`).

### Zero particles: the scenario alone

Count `0` (in the default `--counts`) traces Pong, Pokémon, and the boss fight
with no particles at all, for every particle type: trail and burst are 0, and
a fight target of 0 also drops the minimum burst sizes. What is left is
gameplay and drawing, the baseline the other counts add particle cost to.
Allocators reserve nothing, so they should tie. The basic workload has no
scenario and skips count 0. Its grids are `results/bench-0[-<type>].svg`, and
the scorecard gets a `0 particles` column.

### Per-frame comparison across games

After the summary, `scripts/bench.py` runs every game and particle type at
every count with `--trace`, one fresh process per allocator with no warmup and
one trial, and writes `results/traces/<count>/<game>[-<type>]-<allocator>.csv`.
It repeats that `--trace-runs` times (default 3; later runs add `-run<n>` to
the name). The grid shows the first run. Each count and type gets one chart,
`results/bench-<count>.svg` for the standard particle and
`results/bench-<count>-<type>.svg` for the others (for example
`bench-10k-smoke.svg`): one column per game, one row per metric, one line per
allocator.

| column    | workload at count N                                                                          |
|-----------|----------------------------------------------------------------------------------------------|
| `basic`   | `game-engine --count N --updates F`: frame 0 spawns N, frames 1..F update, the last tears down; once per particle type, skipped at N = 0 |
| `pong`    | CPU vs CPU, `--trail N/45 --burst N/90 --lifetime 45` (steady population about N)            |
| `pokemon` | automated, `--trail 2N/135 --burst N/135 --lifetime 45` (bursts on nearly every turn)        |
| `fight`   | `--replay results/fight.fightrec --particles N` (the first F steps)                           |

F is `--frames` (default 600). The rows:

- FPS: 1 / frame time, rolling median, with a dotted 60 fps line. In the
  game columns a frame is the step plus drawing it to an offscreen canvas
  with the same draw code as the game's window (`--draw`, recorded as
  `draw_ns`); `basic` has no renderer, so its FPS is logic only. The window
  itself also pays to put the picture on screen, is capped at 60 fps, and
  runs extra catch-up updates when a frame is slow, so it shows lower FPS
  than these charts. The legend gives average FPS and "1% low" FPS (the FPS
  of the slowest 1% of frames).
- lowest FPS: rolling min, so allocation stalls show as dips.
- allocator reserved bytes.
- process RSS right now (not peak), read after each step.

Every trace CSV carries `created`, `retired`, and `minor_faults` for that step
and `rss_bytes` after it; the timing excludes these reads. With 3 counts and
600 frames each pass over the games takes well under a minute.

### Which allocator does each game favor?

`scripts/compare.py` (run by `scripts/bench.py` after the traces) reads every
run and charts the median across runs. Frame time includes drawing in the
games, as above. The scorecard and the types chart cover every particle type;
the other charts use the standard particle.

| chart | shows |
|---|---|
| `results/bench-percentiles-1M.png` | frame time from p50 to p99.8 at the largest count, per game |
| `results/bench-tradeoff-1M.png`    | median frame time against median RSS at the largest count |
| `results/bench-boxplot-1M.png`     | box and whisker of every frame time: median, middle half, p1 to p99, and the worst frame |
| `results/bench-breakdown-1M.png`   | stacked bars: average frame time split into update and drawing |
| `results/bench-memory-1M.png`      | peak allocator-reserved and process memory per particle |
| `results/bench-budget.png`         | share of frames slower than 16.7 ms at the counts of 1M or more |
| `results/bench-faults-1M.png`      | minor page faults during the game steps |
| `results/bench-scorecard.png`      | winner for typical FPS, 1% low FPS, and median RSS per game and particle type at every count; a lead under 5% is a tie |
| `results/bench-overhead.png`       | stacked bars: share of the average game frame spent on particles, against the same game at count 0 |
| `results/bench-types-1M.png`       | grouped bars: typical FPS and median RSS per game, particle type, and allocator |

Charts named with a count are drawn for every count of 1M or more.

```sh
python3 scripts/compare.py                      # redraw from existing traces
# 5M takes much longer than the other counts
python3 scripts/bench.py --no-summary --counts 10000 100000 1000000 5000000 --trace-runs 5
```

```sh
python3 scripts/bench.py --no-summary                       # traces and grids only
python3 scripts/bench.py --no-summary --games basic fight --frames 1200
python3 scripts/plot.py --grid --csv results/traces/1M/*.csv --out results/bench-1M.svg
```

### Pong

```sh
cargo run --release --bin play -- --allocator pool --record results/match.pongrec --trace results/live-pool.csv
cargo run --release --bin pong -- --allocator arena --replay results/match.pongrec --trials 10
cargo run --release --bin pong -- --allocator heap --frames 3600 --trials 10
```

`play` opens a 1024x768 window. W/S or Up/Down move the left paddle against
the computer; `--two-player` puts the right paddle on Up/Down. The match ends
when either side reaches `--to` points (default 11; `0` plays until Esc), and
Esc quits early. The window title shows frame rate, live particles, and mean
simulation time per update.

The simulation runs at a fixed 60 Hz step and is deterministic, so a match
is fully described by its config and per-frame input. `--record` writes both
on exit; `pong --replay` re-runs that exact match headlessly through any
allocator, reaching the same score and checksum. Without `--replay`, `pong`
plays the computer against itself. `--no-default-features` builds without
the window and the `play` and `pokemon-window` binaries.

The computer (`pong::Cpu`) is separate from the sim: it reads only paddle
height and ball state and returns an axis, like a keyboard. When the ball
starts approaching it picks a target height (ball height, offset to hit
off-centre) plus one random aim error for that approach, then moves toward it
at 75% of player paddle speed. `--cpu-variance` (both `play` and `pong`,
default 0.5) scales that error as a fraction of paddle reach; `0` makes it
exact. The error is seeded from `--seed`, so matches stay reproducible;
recordings already contain the computer's inputs, so `--replay` rejects it.

### Boss fight

```sh
# 1. Play (and record) a fight. Esc quits and writes the recording.
cargo run --release --bin fight-window -- --record results/fight.fightrec

# Watch it again, here with 1M particles (default: the count it was recorded at)
cargo run --release --bin fight-window -- --replay results/fight.fightrec --particles 1000000

# Render a replay straight to an MP4 (60 fps, 960x640) instead of opening a window
cargo run --release --bin fight-window -- --replay results/fight.fightrec --particles 10000000 --video results/videos/fight-10m.mp4

# 2. Replay it on heap, pool, and arena at ~1k, 10k, 100k, 1M, and 10M live particles.
#    Writes results/fight.csv and results/fight.png (sim time and peak RSS vs load).
python3 scripts/bench_fight.py --replay results/fight.fightrec

# Faster: first 10 s of the fight, plus one per-step chart per load (results/fight-<load>.png)
python3 scripts/bench_fight.py --replay results/fight.fightrec --frames 600 --trace

# One process by hand
cargo run --release --bin fight -- --allocator arena --replay results/fight.fightrec --particles 1000000

# Watch the bench: every measured run opens a window showing the fight as it is timed
python3 scripts/bench_fight.py --replay results/fight.fightrec --watch
cargo run --release --bin fight -- --allocator pool --replay results/fight.fightrec --particles 1000000 --watch
```

With `--watch` each measured run draws its fight in a window (redrawn at most
every 16 ms, so heavy loads replay as fast as they simulate). Each step is
timed on its own and `sim_ns` is the sum of those step times, so drawing is
not counted; peak RSS does include the window. Closing a window stops the
drawing and the run finishes headless. `--watch` needs the default `window`
feature; without it `bench_fight.py` builds headless as before.

`fight-window` opens a 960x640 window (480x320 at 2x). A knight
(Tiny Dungeon sprites by [Kenney](https://kenney.nl), CC0) with a bow fights a
demon with 40 hearts in one room. WASD or arrows move in 8 directions, Space
shoots an arrow the way the knight faces (hold to keep firing, 2.5 per second;
each arrow that reaches the boss costs it a heart), H drinks one of four potions (+2 hearts), F
throws a stream of particles where the knight faces, R restarts after a win
or death, Esc quits. `--particles N` (default 10000) sets the live particle
target; `--allocator` picks the effect storage.

`--replay FILE` turns the window into a viewer: it feeds the recorded inputs
into a fresh fight one step per update, at the recording's particle count or
any `--particles` given, and freezes on the last step. Because particles never
affect gameplay, the fight plays out the same at any count; on Esc after the
last step it reports whether the gameplay checksum matched the recording.
Each step is still replayed even when the machine cannot keep up, so heavy
loads (1M+) play back in slow motion instead of skipping.

`--video FILE` renders the replay offline instead of opening a window: every
step is drawn exactly as the window draws it and piped to `ffmpeg`, encoded
with macOS VideoToolbox (`h264_videotoolbox`). Frames are produced as fast as
the simulation allows and written at a fixed 60 fps, so even a 10M-particle
replay comes out at full speed. Needs `ffmpeg` on `PATH` (`brew install ffmpeg`).

The boss walks toward the knight and gets meaner as it loses hearts: above
two thirds it fires rings and aimed fans of bolts; below that it also flashes
red and charges; in the last third it adds a spinning two-arm spiral. Touching
the boss or a bolt costs a heart, then a second of invulnerability.

Particles are effects only. Every step the room is topped back up to the
target with embers (a quarter as an aura around the boss), and gameplay events
add bursts on top, sized as a share of the target with a floor so small
targets still show them (a target of 0 spawns no particles at all): a shot throws N/200, each arrow and bolt trails N/5000
per step, a hit N/50, a heal N/50, the boss's death N/2, and holding F throws N/40
per step. Live particles therefore never drop below N, and play pushes them
higher; half a second of spraying peaks around 1.5N. `peak_live` reports the
actual high-water mark.

Gameplay never reads particles, so one recording replays identically at every
load. The recording stores the gameplay checksum it ended on, and `fight`
refuses a full replay that does not reproduce it. Recordings from the earlier
sword version (`fight-replay v1`) are rejected outright; record again. `bench_fight.py`
additionally rejects results unless every allocator did identical particle
work at each load and gameplay matched across loads. Each measured trial is
its own process (peak RSS is per process), allocator order is shuffled
reproducibly, and the CSV is rewritten after every load so a long 10M run
keeps what finished.

Arena storage is only freed when nothing in it is alive, and a room full of
embers is never empty. So effects are split into generations: particles
spawned in the same 16-step epoch share one allocator instance, lifetimes are
capped at 120 steps, and a generation is reclaimed as soon as its last
particle dies, then reused for a later epoch. At most nine generations
exist. All three backends use the same generations.

`sim_ns` is the step loop; `setup_ns` builds the fight and its initial N
embers; `teardown_ns` retires everything still alive. Checksums are computed
outside all three. At 10M particles expect roughly 1–1.5 GB peak RSS per
process and tens of milliseconds per step, so a one-minute recording takes
minutes per trial; `--frames` replays a prefix.

### Writing another game

`game_engine::window` holds no Pong code. A game implements `Game` and
hands it to `window::run` with a `WindowConfig`:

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

- `WindowConfig`: title, size, `Scale` (X1/X2/X4/FitScreen), `resizable`,
  `fps` cap (`0` uncapped), simulation `dt`, `quit_key` (`None` to disable),
  and `stats_interval` for the fps/µs title readout (`None` to disable).
- `Game`: `update` runs at the fixed `dt`; `draw` runs once per frame;
  optional `status` appends to the title and `running` returning false ends
  the loop.
- `Controls`: `down`/`pressed`/`released` per key, `axis` for paired keys,
  `mouse` position in canvas pixels, `button_down`/`button_pressed`.
  `pressed` is true on exactly one `update`, even when frames outpace updates.
- `Window` and `FixedStep` stay public for a custom loop.
- minifb is referenced only inside `src/window/`, so swapping the backend
  does not touch game code.

## Full Test

```bash
cargo build --release

# 1. Play one match (ends itself at 11 points, or end early by hitting Esc)
./target/release/play --record results/match.pongrec

# 2. Benchmark it, plus CPU vs CPU, on every allocator
for a in heap pool arena; do
  ./target/release/pong --allocator $a --replay results/match.pongrec \
    --warmups 2 --trials 10 --trace results/trace-human-$a.csv > results/pong-human-$a.csv
  ./target/release/pong --allocator $a --frames 3600 \
    --warmups 2 --trials 10 --trace results/trace-cpu-$a.csv > results/pong-cpu-$a.csv
done

# 3. Check all allocators played the same match: expect one checksum per line
for m in human cpu; do echo $m; awk -F, 'FNR>1 {print $14}' results/pong-$m-*.csv | sort -u; done

# 4. Plot
python3 scripts/plot.py --csv results/trace-*.csv
open results/trace.png
```

## Status

Allocators, workload, peak RSS, the benchmark CLI, and the run script are
implemented. Counts run so far: 10K, 100K, and 1M. Pong is playable in a
window, and recorded matches replay through every allocator headlessly.

Next:

- Plot script under `scripts/`. Read `results/bench.csv` and graph runtime and peak memory against object count.
- 5M object count. Not run yet.

### Pokémon-style backend

`src/pokemon/` implements a headless tile-based monster-catching game using
this engine's `Allocator` trait and `Particle` effects. It includes a small
2D map with walls, tall-grass encounters, a healing center, a Fire starter,
Fire/Grass/Water type advantages, turn-based attacks, catching, fleeing,
experience, leveling, and recovery at the center after defeat. The party holds
one active monster plus five reserves. A full-party catch waits: release a
reserve to keep it, or run to let it go.
Caught monsters can be switched into battle, and healthy reserves take over
when the active monster faints. A full-party defeat returns you to the center.
Healing at the center restores HP and ten capture balls. Battle rewards also
replenish one ball so automated expeditions can continue.

`pokemon-window` draws that same state in a window: a tile field, and a battle
screen with HP bars and a Fight / Catch / Pokemon / Run menu. The sprites in
`assets/pokemon/sprites.png` are original 16px art, not ripped artwork. To drive
it from another frontend, construct `pokemon::Pokemon::<PoolAllocator>::new(Config::default())`,
call `step(Action::Right)` (or another `Action`) for each turn, and read
`state()`. One simulation step is one action, not a real-time movement frame.
Invalid actions do nothing; failed captures and attacks allow a counterattack.
`auto_action()` supplies a deterministic exploration/battle policy for benchmarks.

```sh
# Play in a window (1024x768). Esc quits and saves.
cargo run --release --bin pokemon-window

# Automated expedition, using the same allocator flags as Pong
cargo run --release --no-default-features --bin pokemon -- \
  --allocator pool --frames 3600 --seed 1 --warmups 2 --trials 10 \
  --trace results/pokemon-trace.csv

# Run all three allocators in separate processes and verify identical work
python3 scripts/bench_pokemon.py --frames 3600 --trials 10

# Gameplay, allocator equivalence, and CLI tests also run in normal cargo test
cargo test --no-default-features
```

The CLI emits summary CSV with gameplay outcomes, checksum, particle counts,
peak allocator storage, simulation time, and process peak RSS. `--trace` emits
per-action time, live particles, reserved bytes, wins, catches, particles
created and retired that turn, minor page faults, and current RSS.
`scripts/plot.py` accepts both Pokémon and Pong trace CSVs.
`--burst` controls effects per action and `--lifetime` their lifetime in steps.
All allocators receive identical effects. Particles overlap across turns. Battle completion (win, catch, escape, or full-party
defeat) clears effects and reclaims storage, like a scored point in Pong.
Retiring an individual particle does not reclaim arena storage. Gameplay state is stored normally;
the allocation experiment measures particle effects, as in Pong. Timing columns separate setup, simulation, and teardown. `total_ns` is their
sum; final checksum computation and disk I/O are excluded. Trace observation and drawing are excluded from simulation timing; per-step
clock instrumentation still has overhead. Play interactively with `pokemon-window`;
the headless benchmark uses automated play and remains independent of saves.

#### Window

`pokemon-window` loads `pokemon.save` and saves progress when you exit. Arrows or WASD walk one tile per
press. In a battle those keys move a menu, and Enter, Space, or Z confirms:
Fight, Catch, Pokemon, or Run. Pokemon opens the party; Up and Down pick a
reserve, and confirm sends it out. X or Backspace closes the party. F, C, R,
and 1–5 still attack, catch, run, and switch. H heals on the center. Shift
plus 1–5 releases a reserve outside battle. A full-party catch waits: 1–5
drops a reserve to keep it, and R, X, or Backspace lets it go. F and C still
attack and catch, and Run during a battle still flees. Esc quits and saves.

#### Random encounters and saved progress

New GUI adventures use a fresh random seed. Every successful step into
tall grass has a one-in-three encounter chance, so the number of steps between
encounters varies. Encounters are turn-based, not wall-clock timers: reading a
prompt does not trigger a fight. `--seed 1` makes a new adventure reproducible
for testing; an existing save takes precedence. The headless benchmark retains
its fixed default seed so allocator comparisons stay reproducible.

Tall grass has three species of each element: Charmander, Vulpix, and
Growlithe; Bulbasaur, Oddish, and Bellsprout; Squirtle, Psyduck, and Poliwag.
Descriptions appear in the GUI message log on encounters.

```sh
# Continue your saved adventure, or create one if no save exists
cargo run --release --bin pokemon-window

# Separate save slot
cargo run --release --bin pokemon-window -- --save adventure.save

# Start fresh (replaces the chosen save when you save or quit)
cargo run --release --bin pokemon-window -- --new
```

Exit with Esc to save automatically; run the same command from the same
directory to resume. Snapshots preserve your position,
party, HP, XP, balls, current battle, statistics, random state, and live effects.
They can be loaded with any allocator. A temporary file is flushed and renamed
to replace the save; malformed saves produce an error instead of being silently
overwritten. `--no-save` disables persistence for isolated tests. Forced process
termination does not save unsaved turns.

#### Pokémon allocator experiment (same workflow as Pong)

The primary controlled experiment remains `src/workload.rs`: fixed counts of
identical particles with allocation, update, retirement, and reclamation phases.
Pong and Pokémon are application workloads for checking whether those results
also hold during gameplay. Pokémon measures short-lived particle effects;
it does not compare allocation strategies for party members or map tiles.

```sh
# 1. Play normally, saving progress and recording this session's actions
cargo run --release --bin pokemon-window -- --record results/session.pokemonrec

# 2. Replay the identical session on every allocator, with warmups and repeated trials
python3 scripts/bench_pokemon.py --replay results/session.pokemonrec --trials 10 --warmups 2 --out results/pokemon-human.csv

# 3. Also test increasing effect loads on the same automated adventure
python3 scripts/bench_pokemon.py --bursts 32 256 2048 --frames 3600 --trials 10 --out results/pokemon-auto.csv

# 4. Per-turn chart for a recorded session. Writes the CSV and results/pokemon-diagnostic.png
python3 scripts/bench_pokemon.py --replay results/session.pokemonrec --trials 1 --trace --out results/pokemon-diagnostic.csv
```

A recording includes the exact starting snapshot, random state, action list,
and expected final checksum. This works when continuing an existing save.
Reading descriptions, waiting for keyboard input, saving, and rendering
are excluded from the replay workload. Random events repeat exactly across
allocators. Each replay verifies the recorded checksum; the comparison script
also checks identical gameplay outcomes and particle work across all trials.
The script writes its combined result only after these checks pass.

Each measured trial runs in its own process, with allocator order shuffled
reproducibly between trials. Warmups occur within that process. Summary output
reports median total time, min/max spread, and median peak RSS. Process peak RSS
includes warmups, input parsing, runtime overhead, and optional trace buffers;
`reserved_bytes` measures peak particle allocator storage during the workload.
For replay, restored particles start in a fresh allocator, not the original
allocator's fragmentation state. Setup time includes snapshot restoration.

`setup_ns` covers game construction/restoration, `sim_ns` the action loop, and
`teardown_ns` destruction of the game and remaining effects. `total_ns` sums
those phases; checksum computation and CSV I/O are outside these measurements.
`trace_enabled` distinguishes instrumented runs. Particle work counts refer
only to the measured session, with `initial_live + created - retired = live`
before final cleanup. `frames` is retained for compatibility but means turns
in Pokémon. Use total time for lifecycle comparisons and simulation time for
steady gameplay; do not equate a Pokémon turn with a Pong frame.

Effect-load sweeps change the number of particles per action while preserving
gameplay. Particle lifetimes and battle-boundary reclamation are identical across
allocators. Like Pong between scored points, the arena can grow between battle
endings even as individual particles expire. Report this lifecycle policy with
results rather than generalizing to all games. `--replay` rejects workload overrides to preserve the actual recording.

#### Million-particle workloads (no recording needed)

```sh
# Quick capacity/correctness check: 1M and 5M simultaneously live particles
python3 scripts/bench_pokemon.py --counts 1000000 5000000 --frames 12 --trials 1 --warmups 0 --out results/pokemon-capacity.csv

# Research sweep: 10K through 5M, 100 turns, repeated measurements.
# Also writes results/pokemon-counts.png (simulated FPS and RSS per particle vs object count).
python3 scripts/bench_pokemon.py --counts 10000 100000 1000000 5000000 --frames 100 --trials 10 --warmups 2 --out results/pokemon-counts.csv
```

`--counts` is a controlled peak-live workload: each effect-producing action
creates exactly N particles with a one-turn lifetime. On the next turn those
particles update, retire, and storage is reclaimed before another burst. The
runner verifies that `peak_live` equals N on all three allocators. Total
`created` can be much larger than N. This mode tests repeated allocation and
reclamation at an exact concurrent scale; use `--bursts` with `--lifetime` for
overlapping, longer-lived effects. These are distinct workload policies and
should be reported separately. `--counts` cannot be combined with replay or
lifetime/burst overrides. It uses the automated player and needs no save file.

Replay requires an existing recording. A missing recording is now reported
before building, and benchmark subprocess failures print the actual error
instead of a Python traceback. Progress messages identify the count, trial,
and allocator being run. Larger counts and more turns increase runtime and
memory; the quick check above verifies capacity before the full trial sweep.

#### Matching Pong's benchmark workload

The Pokémon CLI now defaults to the same particle settings as `pong`:
`--frames 3600 --trail 64 --burst 32 --lifetime 45 --dt 0.016666667 --seed 1`.
Every simulation step creates a continuous trail; actions add event bursts.
Existing particles update and retire before the new trail/bursts spawn.
Battle endings clear and reclaim effects before the next batch, like a scored
point in Pong. Effects are also cleared every 240 turns. The arena keeps the
blocks it already reserved.
The script reports `sim_ns` as its primary timing, matching Pong's simulation
measurement; the additional setup/cleanup columns remain available.

```sh
python3 scripts/bench_pokemon.py --frames 3600 --trials 10 --warmups 2 --out results/pokemon-pong-style.csv
```

The script writes `results/pokemon-pong-style.png` in the same three-row layout as a Pong trace: step time, live particles, and reserved memory for heap, pool, and arena. The PNG comes from a separate warmed replay, and the script checks that its gameplay totals match the timed runs. `--trace` records the timing trials themselves; trace callbacks are excluded from `sim_ns`. A count or burst sweep writes the two-panel object-count chart, using median simulated FPS and median whole-process peak RSS per peak live particle. Both axes are logarithmic, since the counts span several orders of magnitude. `--no-plot` skips the PNG. `scripts/plot.py` still reads the CSVs directly.

Use `--trail` to scale continuous particle load and `--bursts` to scale action
bursts while retaining overlapping lifetimes. Actual peak live count depends
on when battles end; inspect `peak_live` rather than interpreting trail size as
concurrent population. `--counts` remains a separate one-turn batch stress test,
with trail disabled. Do not use it for a Pong-style lifecycle comparison.

The games share allocator mechanics and particle defaults, not event frequency:
a Pokémon step is a turn and a Pong step advances the ball. Their curves should
not be expected to match. Existing progress saves remain loadable, but old
recordings require re-recording because the particle workload has changed.
New recordings use version 2, and new saves preserve trail and timestep values.
A resumed save retains its recorded particle configuration; use `--new` for
new defaults. Existing CSVs are historical and are not rewritten automatically.


### One-command Pokémon test suite

```sh
# Requires Rust and a Python environment with matplotlib.
python3 -m pip install matplotlib
python3 scripts/test_pokemon.py

# Longer benchmark, 10k through 5 million live particles (10 repeats).
python3 scripts/test_pokemon.py --preset full

# Customize repeats, seeds, and destination.
python3 scripts/test_pokemon.py --trials 5 --seeds 7 42 --out results/my-run
```

The quick preset runs Pokémon unit/CLI tests and Python chart tests, then
compares all three allocators across three deterministic expedition seeds and
1k, 10k, and 100k particle loads, with three timing trials per case. Each run
checks gameplay checksums and particle totals across allocators. Failure stops
the suite with a nonzero exit code. Runs are sequential to avoid competing for
CPU and memory; use a different output directory to retain earlier results.

`results/pokemon-suite/` contains an expedition trace chart per seed,
`scaling.png`, raw CSV measurements, and `run.json` with the commands, platform,
timestamps, and pass/fail status. The scaling chart follows the Boss Fight
example: median simulated steps per second and whole-process peak RSS per peak
live particle, with interquartile error bars. FPS here measures headless logic,
not rendering or playable frame rate. RSS includes process overhead, whereas
the expedition chart shows allocator-reserved memory. Timed samples exclude
trace collection; separate deterministic runs generate the trace charts.


### Pokémon scaling: 10k to 5 million particles

```sh
# Correctness tests, three expedition seeds, then six particle loads × three allocators × three trials.
python3 scripts/test_pokemon.py --preset scaling --out results/pokemon-5m

# Choose your own loads, trial length, and repeats.
python3 scripts/test_pokemon.py --counts 10000 100000 1000000 5000000 --frames 60 --trials 5

# Only run the particle benchmark and chart, without the test suite or expeditions.
python3 scripts/bench_pokemon.py --counts 10000 100000 500000 1000000 2500000 5000000 --frames 30 --trials 3 --warmups 1 --out results/pokemon-scaling.csv
```

The `scaling` preset measures 10k, 100k, 500k, 1M, 2.5M, 5M, and 10M peak live
particles over 30 turns per trial. `full` uses the same loads with 100 turns and
10 repeats. Counts are particle effects, not Pokémon characters. The suite now
maintains these live targets after every turn, like Boss Fight. The separate
`bench_pokemon.py --counts` option retains the original one-turn churn test. These are
headless simulation benchmarks, not window-rendering benchmarks.

Expired effect batches now reclaim arena storage as soon as no live handles
remain, so repeated short-lived bursts reuse blocks rather than accumulating
memory until a battle reset. Effect spawning also reserves handle capacity
once per batch. A regression test checks storage reuse over 100 batches and
checks gameplay/particle checksums against the pool allocator.


### Pokémon implementation structure

Like Boss Fight, Pokémon keeps deterministic game rules independent from
allocator-backed effects and rendering:

- `src/pokemon/gameplay.rs`: battle turns, pending catches, exploration, party
  switching, healing, and rewards. Each mode has its own action handler.
- `src/pokemon/effects.rs`: effect creation, aging, retirement, and safe arena
  reuse after the last live handle expires.
- `src/pokemon/mod.rs`: public game state, turn orchestration, automated input,
  checksums, and benchmark driving.
- `render.rs`, `save.rs`, and `replay.rs`: presentation and I/O.

`Pokemon::game_checksum()` includes gameplay state, turn number, and RNG state,
but excludes effects. The benchmark CSV exposes this as `game_checksum` and
rejects a sweep if changing particle load changes gameplay. The existing full
`checksum()` still includes effects and preserves the save/replay checksum
format. Tests compare gameplay after every turn across seeds, particle counts,
lifetimes, timesteps, and allocators, and check invalid battle commands do not
consume resources or advance gameplay RNG.

### Watch automated Pokémon play in the GUI

```sh
cargo run --release --bin pokemon-window -- --autoplay

# Use the original headless benchmark policy; close after 3,600 turns.
cargo run --release --bin pokemon-window -- --autoplay --benchmark-policy --seed 1 --trail 64 --turns 3600 --turn-delay 1

# Record visible autoplay for later headless benchmarking.
cargo run --release --bin pokemon-window -- --autoplay --record results/autoplay.pokemonrec --turns 600
```

Autoplay explores both grass patches, routes around walls, battles and catches
wild monsters, and returns to the center when health or balls run low. It starts
a fresh seed-1 game by default. Use `--benchmark-policy` to watch the original
headless benchmark patrol instead. It never loads or overwrites
`pokemon.save`. Press **P** to pause/resume or **Esc** to close. The default
pacing is about 10 turns per second; `--turn-delay 1` runs up to 60 turns per
second. Rendering between turns does not insert extra game actions. The title
shows autoplay status and turn count. GUI FPS includes rendering and pacing,
so it is not interchangeable with the headless scaling chart's simulation FPS.


### Watch Pokémon benchmarks like Boss Fight

```sh
# Record GUI autoplay (or omit --autoplay to play yourself).
cargo run --release --bin pokemon-window -- --autoplay --turns 120 --turn-delay 1 --record results/pokemon-demo.pokemonrec

# Replay the SAME recorded actions at each load, in a window, on all allocators.
python3 scripts/bench_pokemon.py --replay results/pokemon-demo.pokemonrec --particles 10000 100000 500000 1000000 2500000 5000000 --trials 3 --warmups 1 --watch --out results/pokemon-watched.csv

# One-command correctness suite plus a visible 10k–5M sweep; no recording needed.
python3 scripts/test_pokemon.py --preset scaling --watch

# Or use your recording in that suite.
python3 scripts/test_pokemon.py --preset scaling --watch --replay results/pokemon-demo.pokemonrec
```

`--particles` maintains an exact live effect target after every turn, including
battle transitions. It changes visual effects only. Without a recording it uses
the GUI exploration policy. `--counts` remains a separate one-turn churn test.
Warmups run headlessly; `--watch` displays measured trials, redrawing at most
once per 16 ms. Closing a trial window or pressing Esc lets that trial finish
headlessly, as in Boss Fight. Further trials open their own windows.

The original recording is validated before scaling; gameplay checksums must
match it at every load, and full checksums/particle work must match across
allocators at each load. CSV results are saved after each successful load.
Watch/trace simulation timing sums step times and excludes drawing and observer
callbacks. Peak process RSS includes GUI resources when watching, so compare
watched and headless memory results separately. The CSV tags watched runs with
`watch` and records the requested `particles`. GUI windows are unpaced benchmark
views: short trials may finish quickly. Use GUI autoplay for leisurely viewing.
