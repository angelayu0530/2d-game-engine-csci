#!/usr/bin/env python3
"""Benchmark every allocator. Every chart is its own image under results/charts/.

1. Summary: the basic workload, repeated per particle type, allocator, and count
   (results/bench.csv). Charts: runtime and memory per particle type, and the memory one
   more object costs.
2. Traces: every game at every count and particle type, one fresh process per allocator,
   one CSV row per frame (results/traces/<count>/<game>[-<type>]-<allocator>.csv; no suffix
   for the standard 20 B particle). Charts per count and game: <count>/fps-<game>.png,
   low-fps, reserved, and rss; other particle types go in <count>/<type>/. Count 0 runs every
   game with no particles at all, the cost of the scenario alone; basic skips it. Each trace
   is repeated --trace-runs times.
3. Comparison: box plot, memory, page fault, frame-time breakdown, and particle type charts,
   and a winner scorecard, from those traces (see compare.py).
4. Lifetime sweep (--lifetimes): Pong, Pokemon, and the boss fight at one count with every
   particle lifetime scaled by each factor, keeping the live count the same, so shorter
   lifetimes mean more allocation per frame. Traces in results/traces/lifetime/<count>/x<factor>/,
   charts <count>/lifetime-fps-<game>.png and lifetime-rss-<game>.png.
"""

import argparse
import csv
import io
import statistics
import subprocess
import sys
from pathlib import Path

from bench_pokemon import plot_python, run_plot

ROOT = Path(__file__).resolve().parent.parent
RELEASE = ROOT / "target" / "release"
BIN = RELEASE / "game-engine"
ALLOCATORS = ["heap", "pool", "arena"]
GAMES = ["basic", "pong", "pokemon", "fight"]
# Basic particles all live until teardown, so their lifetime changes nothing.
LIFETIME_GAMES = ["pong", "pokemon", "fight"]
# `game-engine --particle-type` values, smallest first: 8, 20, 48, and 128 bytes.
PARTICLE_TYPES = ["spark", "standard", "smoke", "debris"]
# Particle lifetime in steps for Pong and Pokemon (both binaries' default).
LIFETIME = 45
# Summary columns that must match across allocators, where a game reports them.
SUMMARY_WORK = ["checksum", "game_checksum", "created", "retired", "particle_updates", "peak_live"]
# Trace columns that describe the workload, not its cost.
TRACE_WORK = ["frame", "live", "created", "retired"]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--runs", type=int, default=3, help="summary: processes per allocator and count")
    parser.add_argument("--counts", type=int, nargs="+", default=[0, 10_000, 100_000, 1_000_000],
                        help="target live particles; 0 traces the games alone (the summary skips it)")
    parser.add_argument("--particle-types", nargs="+", choices=PARTICLE_TYPES, default=PARTICLE_TYPES,
                        help="object types for the basic workload and every game")
    parser.add_argument("--allocators", nargs="+", choices=ALLOCATORS, default=ALLOCATORS)
    parser.add_argument("--updates", type=int, default=100, help="summary: update passes per trial")
    parser.add_argument("--warmups", type=int, default=2, help="summary: warmup runs per process")
    parser.add_argument("--trials", type=int, default=10, help="summary: measured trials per process")
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "bench.csv")
    parser.add_argument("--games", nargs="+", choices=GAMES, default=GAMES, help="traces: games to run")
    parser.add_argument("--frames", type=int, default=600,
                        help="traces: frames per game (basic: update passes, plus spawn and teardown)")
    parser.add_argument("--fight-replay", type=Path, default=ROOT / "results" / "fight.fightrec",
                        help="traces: boss fight recorded with fight-window --record")
    parser.add_argument("--trace-dir", type=Path, default=ROOT / "results" / "traces")
    parser.add_argument("--trace-runs", type=int, default=3,
                        help="traces: processes per game, allocator, and count (per-frame charts show the first)")
    parser.add_argument("--lifetimes", type=float, nargs="+", metavar="FACTOR",
                        help="also sweep particle lifetime: multiples of each game's default, e.g. 0.25 0.5 1 2 4")
    parser.add_argument("--lifetime-count", type=int,
                        help="live particle target for the lifetime sweep (default: the largest --counts)")
    parser.add_argument("--no-summary", action="store_true", help="skip the basic-workload summary")
    parser.add_argument("--no-traces", action="store_true", help="skip the per-frame game traces")
    parser.add_argument("--charts", type=Path, default=ROOT / "results" / "charts", help="chart folder")
    parser.add_argument("--no-plot", action="store_true", help="write CSVs only")
    args = parser.parse_args()
    if args.frames <= 0 or args.trace_runs <= 0:
        parser.error("--frames and --trace-runs must be positive")
    if any(count < 0 for count in args.counts):
        parser.error("--counts must not be negative")
    if args.lifetimes and any(factor <= 0 for factor in args.lifetimes):
        parser.error("--lifetimes must be positive")
    lifetime_count = args.lifetime_count or max(args.counts)
    if args.lifetimes and lifetime_count <= 0:
        parser.error("the lifetime sweep needs a particle count above 0")
    if (args.lifetimes or not args.no_traces) and "fight" in args.games and not args.fight_replay.is_file():
        parser.error(f"no fight recording at {args.fight_replay}; record one with "
                     "fight-window --record, or drop fight from --games")
    python = None
    if not args.no_plot:
        python = plot_python()
        if python is None:
            parser.error("matplotlib is required for charts: pip install matplotlib, or pass --no-plot")

    subprocess.run(["cargo", "build", "--release", "--quiet"], cwd=ROOT, check=True)

    if not args.no_summary and any(count > 0 for count in args.counts):
        run_summary(args)
        if python:
            run_plot(python, [args.out], args.charts, args.out.stem)
    if not args.no_traces:
        traced = []
        for count in sorted(args.counts):
            by_type = run_traces(args, count)
            if by_type:
                traced.append(count)
            for particle, paths in by_type.items() if python else ():
                label = format_count(count)
                load = "No particles, scenario only" if count == 0 else f"{label} target live particles"
                kind = "" if particle == "standard" else f", {particle} particles"
                note = f"{load}{kind}, one fresh process per allocator, no warmup."
                folder = args.charts / label
                if particle != "standard":
                    folder /= particle
                run_plot(python, paths, folder, "", extra=["--frame-metrics", "--note", note])
        if python and traced and len(args.allocators) > 1:
            subprocess.run(
                [python, str(ROOT / "scripts" / "compare.py"), "--trace-dir", str(args.trace_dir),
                 "--counts", *[format_count(count) for count in traced],
                 "--out-dir", str(args.charts)],
                check=True,
            )
    if args.lifetimes:
        folder = run_lifetime_sweep(args, lifetime_count)
        if python and len(args.allocators) > 1:
            subprocess.run(
                [python, str(ROOT / "scripts" / "compare.py"), "--lifetime-dir", str(folder),
                 "--out-dir", str(args.charts / format_count(lifetime_count))],
                check=True,
            )


def run_summary(args):
    rows = []
    counts = [count for count in args.counts if count > 0]
    for count in counts:
        for particle in args.particle_types:
            for allocator in args.allocators:
                for run in range(args.runs):
                    print(f"{allocator:>5} {particle:>8} count={count} run {run + 1}/{args.runs}",
                          file=sys.stderr)
                    out = subprocess.run(
                        [
                            str(BIN),
                            f"--allocator={allocator}",
                            f"--particle-type={particle}",
                            f"--count={count}",
                            f"--updates={args.updates}",
                            f"--warmups={args.warmups}",
                            f"--trials={args.trials}",
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                    ).stdout
                    for row in csv.DictReader(io.StringIO(out)):
                        row["run"] = str(run)
                        rows.append(row)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["run"] + [k for k in rows[0] if k != "run"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote {len(rows)} rows to {args.out}", file=sys.stderr)

    summarize(rows, counts, args.particle_types, args.allocators)


def trace_name(game, particle):
    return game if particle == "standard" else f"{game}-{particle}"


def split_trace_name(name):
    game, _, particle = name.partition("-")
    return game, particle or "standard"


def run_traces(args, count):
    """Trace every game, particle type, and allocator --trace-runs times; return the first
    run's paths by particle type."""
    folder = args.trace_dir / format_count(count)
    folder.mkdir(parents=True, exist_ok=True)
    paths = {}
    for particle in args.particle_types:
        for game in args.games:
            if game == "basic" and count == 0:
                continue
            paths.setdefault(particle, []).extend(trace_game(args, count, folder, trace_name(game, particle)))
    return paths


def run_lifetime_sweep(args, count):
    """Trace the games at `count` with every lifetime factor; return the sweep's folder."""
    root = args.trace_dir / "lifetime" / format_count(count)
    for factor in sorted(args.lifetimes):
        folder = root / f"x{factor:g}"
        folder.mkdir(parents=True, exist_ok=True)
        for game in (g for g in LIFETIME_GAMES if g in args.games):
            trace_game(args, count, folder, game, factor)
    return root


def trace_game(args, count, folder, game, lifetime=1.0):
    """Trace one game (with its particle type suffix) on every allocator; return the first
    run's paths. `lifetime` scales the game's default particle lifetime."""
    # Drop earlier repeats so compare.py never mixes sweeps.
    for allocator in ALLOCATORS:
        for stale in folder.glob(f"{game}-{allocator}-run*.csv"):
            stale.unlink()
    paths = []
    first = {}
    for run in range(args.trace_runs):
        summaries, traces = {}, {}
        # Rotate the order so no allocator always runs first.
        shift = run % len(args.allocators)
        for allocator in args.allocators[shift:] + args.allocators[:shift]:
            suffix = f"-run{run + 1}" if run else ""
            path = folder / f"{game}-{allocator}{suffix}.csv"
            life = "" if lifetime == 1 else f" lifetime x{lifetime:g}"
            print(f"trace {game:>14} {allocator:>5} count={count}{life} run {run + 1}/{args.trace_runs}",
                  file=sys.stderr)
            summaries[allocator] = run_one(trace_command(game, allocator, count, args, path, lifetime),
                                           f"{game}, {allocator}, count={count}")
            with path.open(newline="") as f:
                traces[allocator] = list(csv.DictReader(f))
            if not run:
                paths.append(path)
        check_same_work(game, count, summaries, traces)
        if not run:
            first = (summaries, traces)
    summarize_traces(game, count, *first)
    return paths


def trace_command(game, allocator, count, args, trace, lifetime=1.0):
    game, particle = split_trace_name(game)
    common = ["--allocator", allocator, "--particle-type", particle, "--warmups", "0", "--trials", "1",
              "--trace", str(trace)]
    frames = str(args.frames)
    if game == "basic":
        return [str(BIN), "--count", str(count), "--updates", frames, *common]
    # Games also draw every frame offscreen, as their windows do, so FPS includes drawing.
    if game == "fight":
        return [str(RELEASE / "fight"), "--replay", str(args.fight_replay),
                "--particles", str(count), "--life-percent", str(max(1, round(100 * lifetime))),
                "--frames", frames, "--draw", *common]
    steps = max(1, round(LIFETIME * lifetime))
    trail, burst = effect_load(game, count, steps)
    return [str(RELEASE / game), "--frames", frames, "--trail", str(trail), "--burst", str(burst),
            "--lifetime", str(steps), "--draw", *common]


def effect_load(game, count, lifetime=LIFETIME):
    """Trail and burst sizes, in the games' default 2:1 ratio, that keep about `count`
    particles alive. Pong bursts only on bounces and points; Pokemon bursts on nearly
    every turn, so its trail carries two thirds of the load."""
    per_step = count / lifetime
    trail = per_step if game == "pong" else per_step * 2 / 3
    return round(trail), round(trail / 2)


def run_one(command, label):
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "no output (killed?)"
        sys.exit(f"{label} failed (exit {result.returncode}):\n{detail}")
    rows = list(csv.DictReader(io.StringIO(result.stdout)))
    if len(rows) != 1:
        sys.exit(f"{label}: expected one summary row, got {len(rows)}")
    return rows[0]


def check_same_work(game, count, summaries, traces):
    allocators = list(summaries)
    first = allocators[0]
    for allocator in allocators[1:]:
        for field in SUMMARY_WORK:
            if field in summaries[first] and summaries[allocator][field] != summaries[first][field]:
                sys.exit(f"{game} count={count}: {field} differs between {first} and {allocator}")
        a, b = traces[first], traces[allocator]
        if len(a) != len(b) or any(x[f] != y[f] for x, y in zip(a, b) for f in TRACE_WORK):
            sys.exit(f"{game} count={count}: per-frame workload differs between {first} and {allocator}")


def summarize_traces(game, count, summaries, traces):
    print(f"\n{game} count={count}: {len(next(iter(traces.values())))} frames")
    print(f"{'allocator':<9} {'avg fps':>9} {'median fps':>11} {'1% low fps':>11} {'min fps':>8} "
          f"{'peak live':>10} {'reserved MB':>12} {'peak RSS MB':>12} {'faults':>8}")
    for allocator, rows in traces.items():
        steps = [(int(r["step_ns"]) + int(r.get("draw_ns", 0))) / 1e9 for r in rows]
        p99 = statistics.quantiles(steps, n=100)[98] if len(steps) >= 2 else steps[0]
        print(
            f"{allocator:<9} {len(steps) / sum(steps):>9.0f} {1 / statistics.median(steps):>11.0f} "
            f"{1 / p99:>11.0f} {1 / max(steps):>8.0f} {max(int(r['live']) for r in rows):>10} "
            f"{max(int(r['reserved_bytes']) for r in rows) / 1e6:>12.2f} "
            f"{int(summaries[allocator]['peak_rss_bytes']) / 1e6:>12.2f} "
            f"{sum(int(r['minor_faults']) for r in rows):>8}"
        )


def summarize(rows, counts, particle_types, allocators) -> None:
    print(
        f"{'allocator':<9} {'particle':<8} {'bytes':>5} {'count':>9} {'total ms':>10} {'spread':>8} "
        f"{'spawn ms':>9} {'update ms':>10} {'retire ms':>10} {'reclaim ms':>11} {'Mupd/s':>8} "
        f"{'reserved MB':>12} {'peak RSS MB':>12}"
    )
    for count in counts:
        for particle in particle_types:
            checksums = set()
            for allocator in allocators:
                group = [r for r in rows if r["allocator"] == allocator and r["particle"] == particle
                         and int(r["count"]) == count]
                if not group:
                    continue
                checksums.update(r["checksum"] for r in group)

                def ms(field):
                    return statistics.median(int(r[field]) for r in group) / 1e6

                totals = [int(r["total_ns"]) / 1e6 for r in group]
                updates = int(group[0]["updates"])
                update_s = ms("update_ns") / 1e3
                print(
                    f"{allocator:<9} {particle:<8} {group[0]['particle_bytes']:>5} {count:>9} "
                    f"{statistics.median(totals):>10.2f} "
                    f"{spread(totals):>7.1f}% {ms('spawn_ns'):>9.2f} {ms('update_ns'):>10.2f} "
                    f"{ms('retire_ns'):>10.2f} {ms('reclaim_ns'):>11.2f} "
                    f"{count * updates / update_s / 1e6:>8.1f} "
                    f"{max(int(r['reserved_bytes']) for r in group) / 1e6:>12.2f} "
                    f"{max(int(r['peak_rss_bytes']) for r in group) / 1e6:>12.2f}"
                )
            if len(checksums) > 1:
                sys.exit(f"{particle} checksum mismatch at count={count}: {sorted(checksums)}")


def spread(values) -> float:
    if len(values) < 2:
        return 0.0
    q1, _, q3 = statistics.quantiles(values, n=4)
    return (q3 - q1) / statistics.median(values) * 100


def format_count(count: int) -> str:
    if count >= 1_000_000 and count % 1_000_000 == 0:
        return f"{count // 1_000_000}M"
    if count >= 1_000 and count % 1_000 == 0:
        return f"{count // 1_000}k"
    return str(count)


if __name__ == "__main__":
    main()
