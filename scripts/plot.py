#!/usr/bin/env python3
"""Chart benchmark CSVs. Every chart is its own single-panel image, sized for a slide.

Input decides the charts (files go to --out-dir, named <prefix>-<chart>.<format>):

  bench.csv (basic workload)       runtime, memory              vs. object count, per particle type,
                                   and object-bytes             memory one more object costs, per type
  game summary CSV, several loads  fps (or sim-time), memory    vs. particle load
  trace CSVs                       step, live, reserved         vs. frame, per game
  trace CSVs with --frame-metrics  fps, low-fps, reserved, rss  vs. frame, per game
"""

import argparse
import csv
import statistics
import sys
from collections import defaultdict
from pathlib import Path

try:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter
except ImportError:
    sys.exit("matplotlib is required: pip install matplotlib")

ROOT = Path(__file__).resolve().parent.parent
ALLOCATORS = ["heap", "pool", "arena"]
# Distinct in hue and lightness, so colour-blind readers can tell them apart too.
COLORS = {"heap": "#e8892e", "pool": "#d7301f", "arena": "#8e1650"}
MARKERS = {"heap": "o", "pool": "s", "arena": "^"}
LINESTYLES = {"heap": "solid", "pool": "dashed", "arena": "dashdot"}
REQUIRED = ("allocator", "count", "total_ns", "peak_rss_bytes")
TRACE_REQUIRED = ("allocator", "trial", "frame", "step_ns", "live", "reserved_bytes")
# Per-step allocation churn and process memory; traces from older binaries lack them.
TRACE_MEMORY = ("created", "retired", "minor_faults", "rss_bytes")
MODES = ["basic-spark", "basic", "basic-smoke", "basic-debris", "cpu-vs-cpu", "human-replay", "human-live",
         "pokemon-auto", "pokemon-replay", "fight-replay"]
GAME_TITLES = {
    "basic-spark": "Basic workload, 8 B spark",
    "basic": "Basic workload",
    "basic-smoke": "Basic workload, 48 B smoke",
    "basic-debris": "Basic workload, 128 B debris",
    "cpu-vs-cpu": "Pong (CPU vs CPU)",
    "human-replay": "Pong (human replay)",
    "human-live": "Pong (live window)",
    "pokemon-auto": "Pokémon (automated)",
    "pokemon-replay": "Pokémon (replay)",
    "fight-replay": "Boss fight (replay)",
}
# File-name form of each mode; bench.py names its trace files with the same words. The particle
# type of a basic run goes in the folder name, like the games'.
SLUGS = {
    "basic-spark": "basic",
    "basic": "basic",
    "basic-smoke": "basic",
    "basic-debris": "basic",
    "cpu-vs-cpu": "pong",
    "human-replay": "pong-replay",
    "human-live": "pong-live",
    "pokemon-auto": "pokemon",
    "pokemon-replay": "pokemon-replay",
    "fight-replay": "fight",
}
SMOOTH_FRAMES = 30
# size_of::<Particle>() in src/particle.rs (pos, vel: [f32; 2], lifetime: u32), the standard type.
PARTICLE_BYTES = 20
FRAME_BUDGET_MS = 1000 / 60
FIGSIZE = (10, 5.625)
SERIF = {"fontfamily": "serif"}

plt.rcParams.update({
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.titlesize": 10.5,
    "axes.titlecolor": "0.35",
    "legend.frameon": False,
})




def chart(title, subtitle="", figsize=FIGSIZE):
    """One figure, one axes: a serif title and a grey note under it."""
    fig, ax = plt.subplots(figsize=figsize, layout="constrained")
    fig.suptitle(title, fontsize=18, **SERIF)
    if subtitle:
        ax.set_title(subtitle, loc="left")
    return fig, ax


def save(fig, out_dir: Path, name: str, fmt: str = "png") -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}.{fmt}"
    fig.savefig(path, dpi=200)
    plt.close(fig)
    return path


def reference_line(ax, value, label, below=False):
    ax.axhline(value, color="0.35", linewidth=1, linestyle=":")
    ax.annotate(label, (0.01, value), xycoords=("axes fraction", "data"), xytext=(0, -11 if below else 3),
                textcoords="offset points", fontsize=8.5, color="0.3")


def log_y(ax):
    """Log y axis labelled with plain numbers at 1, 2, and 5 of each decade."""
    ax.set_yscale("log")
    ax.yaxis.set_major_locator(LogLocator(subs=(1, 2, 5)))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}" if v >= 1 else f"{v:g}"))
    ax.yaxis.set_minor_formatter(NullFormatter())


def style(allocator):
    return {"color": COLORS.get(allocator, "0.4"), "linestyle": LINESTYLES.get(allocator, "solid")}


def format_count(count: int) -> str:
    if count >= 1_000_000 and count % 1_000_000 == 0:
        return f"{count // 1_000_000}M"
    if count >= 1_000 and count % 1_000 == 0:
        return f"{count // 1_000}k"
    return str(count)




def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--csv", type=Path, nargs="+", default=[ROOT / "results" / "bench.csv"])
    parser.add_argument("--out-dir", type=Path, default=ROOT / "results" / "charts")
    parser.add_argument("--prefix", help="file name prefix; '' for none (default: the first CSV's name)")
    parser.add_argument("--format", choices=["png", "svg"], default="png")
    parser.add_argument("--frame-metrics", action="store_true",
                        help="trace CSVs: FPS, lowest FPS, reserved memory, and RSS per frame")
    parser.add_argument("--note", help="extra line under each --frame-metrics title")
    args = parser.parse_args()
    prefix = args.csv[0].stem if args.prefix is None else args.prefix

    tables = [load_rows(path) for path in args.csv]
    try:
        if all(is_trace(fields) for fields, _ in tables):
            traces = trace_series(args.csv, [rows for _, rows in tables])
            charts = frame_metric_charts(traces, args.note) if args.frame_metrics else trace_charts(traces)
            print_trace_table(traces)
        elif args.frame_metrics:
            sys.exit("--frame-metrics needs trace CSVs")
        elif len(tables) == 1 and is_bench(tables[0][0]):
            charts = bench_charts(tables[0][1])
        elif len(tables) == 1 and is_game_summary(tables[0][0]):
            charts = game_summary_charts(tables[0][1])
        elif len(tables) == 1:
            missing = [name for name in REQUIRED if name not in tables[0][0]]
            sys.exit(f"{args.csv[0]} is missing columns: {', '.join(missing)}")
        else:
            sys.exit("pass one bench.csv, one game summary CSV, or one or more trace CSVs")
        for name, fig in charts:
            path = save(fig, args.out_dir, f"{prefix}-{name}" if prefix else name, args.format)
            print(f"wrote {path}", file=sys.stderr)
    except ValueError as error:
        sys.exit(str(error))


def load_rows(path: Path):
    if not path.is_file():
        sys.exit(f"no such file: {path}")
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []
        rows = list(reader)
    if not rows:
        sys.exit(f"{path} has no data rows")
    return fields, rows


def is_trace(fields) -> bool:
    return all(name in fields for name in TRACE_REQUIRED)


def is_bench(fields) -> bool:
    return all(name in fields for name in REQUIRED)


def is_game_summary(fields) -> bool:
    return {"allocator", "sim_ns", "peak_rss_bytes"} <= set(fields) and (
        "peak_live" in fields or "burst" in fields
    )




def particle_types(rows):
    """[(name, bytes)], smallest first."""
    found = {row.get("particle", "standard"): int(row.get("particle_bytes", PARTICLE_BYTES)) for row in rows}
    return sorted(found.items(), key=lambda item: item[1])


def bench_charts(rows):
    """Runtime and memory against object count for each particle type, and the memory one more
    object costs for every type."""
    types = particle_types(rows)
    note = "Median of all trials; bars span the middle half. Lower is better."
    for particle, size in types:
        picked = [row for row in rows if row.get("particle", "standard") == particle]
        counts, allocators, grouped = series(picked)
        print(f"{particle} ({size} B)")
        print_table(counts, allocators, grouped)
        suffix = "" if len(types) == 1 else f"-{particle}"
        kind = f", {particle} ({size} B)" if len(types) > 1 else ""
        yield f"runtime{suffix}", scaling_chart(
            counts, allocators, grouped, "total_ns", 1e6, "median total runtime (ms)",
            f"Basic Workload: Runtime{kind}", note)
        yield f"memory{suffix}", scaling_chart(
            counts, allocators, grouped, "peak_rss_bytes", 1e6, "median peak RSS (MB)",
            f"Basic Workload: Peak Memory{kind}", note)
    counts, allocators, _ = series(rows)
    if len(counts) >= 2:
        yield "object-bytes", object_bytes_chart(rows, types, counts[0], counts[-1], allocators)


def object_bytes_chart(rows, types, low, high, allocators):
    """Process memory one more object costs: the growth of median peak RSS from `low` to `high`
    objects, so the fixed cost of the process cancels out."""
    def rss(particle, allocator, count):
        group = [int(row["peak_rss_bytes"]) for row in rows if row.get("particle", "standard") == particle
                 and row["allocator"] == allocator and int(row["count"]) == count]
        return statistics.median(group) if group else None

    fig, ax = chart("How Much Memory Does One More Object Cost?",
                    f"(peak RSS at {format_count(high)} − at {format_count(low)}) / {high - low:,} objects. "
                    "Lower is better.\nIncludes the handle array: 8 B per object for heap and arena, 4 B for pool.")
    width = 0.8 / len(allocators)
    for index, allocator in enumerate(allocators):
        for x, (particle, _) in enumerate(types):
            top, bottom = rss(particle, allocator, high), rss(particle, allocator, low)
            if top is None or bottom is None:
                continue
            value = (top - bottom) / (high - low)
            at = x + (index - (len(allocators) - 1) / 2) * width
            ax.bar(at, value, width * 0.9, color=COLORS.get(allocator, "0.4"), edgecolor="white",
                   label=allocator if x == 0 else None)
            ax.annotate(f"{value:.0f}", (at, value), xytext=(0, 2), textcoords="offset points",
                        ha="center", fontsize=9)
    for x, (_, size) in enumerate(types):
        ax.hlines(size, x - 0.45, x + 0.45, color="0.2", linestyle=":", linewidth=1.4,
                  label="object size" if x == 0 else None)
    ax.set_xticks(range(len(types)), [f"{name}\n{size} B" for name, size in types], fontsize=11)
    ax.set_ylabel("bytes per object")
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_axisbelow(True)
    ax.legend(fontsize=10)
    return fig


def scale_axis(rows):
    def values(name):
        if not rows or name not in rows[0]:
            return set()
        return {int(row[name]) for row in rows if row.get(name) not in (None, "")}

    particles = values("particles")
    if len(particles) >= 2:
        return "particles", "target live particles"
    live = values("peak_live")
    burst = values("burst")
    if len(live) >= 2 and live == burst:
        return "peak_live", "object count"
    if len(live) >= 2:
        return "peak_live", "peak live particles"
    if len(burst) >= 2:
        return "burst", "effects per action"
    return None, None


def game_name(rows) -> str:
    first = rows[0]
    if first.get("mode", "").startswith("pokemon-"):
        return "Pokémon"
    if "knight_hp" in first:
        return "Boss Fight"
    if "score_left" in first:
        return "Pong"
    return "Game"


def per_frame_rows(rows):
    """Copies of rows with fps (simulated steps per second) and RSS per peak live particle."""
    out = []
    for row in rows:
        if any(int(row[key]) <= 0 for key in ("frames", "sim_ns", "peak_live")):
            raise ValueError("FPS charts require positive frames, sim_ns, and peak_live")
        out.append(dict(row, fps=str(int(row["frames"]) * 1e9 / int(row["sim_ns"])),
                        rss_per_particle=str(int(row["peak_rss_bytes"]) / int(row["peak_live"]))))
    return out


def game_summary_charts(rows):
    field, xlabel = scale_axis(rows)
    if field is None:
        raise ValueError("summary CSV has one particle load. "
                         "Pass trace CSVs to plot step time, live particles, and reserved memory.")
    game = game_name(rows)
    note = "Median of all trials; bars span the middle half."
    if all("frames" in row for row in rows):
        # Each simulation step counts as a frame; drawing is not included.
        rows = per_frame_rows(rows)
        counts, allocators, grouped = series(rows, field)
        print_table(counts, allocators, grouped, time_field="fps", time_header="fps", scale=1)
        print_per_particle(counts, allocators, grouped)
        yield "fps", scaling_chart(
            counts, allocators, grouped, "fps", 1, "simulated frames per second",
            f"{game}: Frames per Second", f"Game logic only, no drawing. {note} Higher is better.",
            xlabel=xlabel, log=True, lines=[(60, "60 fps"), (30, "30 fps")], unit="fps")
        yield "memory", scaling_chart(
            counts, allocators, grouped, "rss_per_particle", 1, "peak RSS per peak live particle (bytes)",
            f"{game}: Memory per Particle", f"Whole process. {note} Lower is better.",
            xlabel=xlabel, log=True, lines=[(PARTICLE_BYTES, f"one particle ({PARTICLE_BYTES} B)")], unit="B")
        return
    counts, allocators, grouped = series(rows, field)
    print_table(counts, allocators, grouped, time_field="sim_ns", time_header="sim ms")
    yield "sim-time", scaling_chart(
        counts, allocators, grouped, "sim_ns", 1e6, "median simulation time (ms)",
        f"{game}: Simulation Time", f"{note} Lower is better.", xlabel=xlabel, log=True)
    yield "memory", scaling_chart(
        counts, allocators, grouped, "peak_rss_bytes", 1e6, "median peak RSS (MB)",
        f"{game}: Peak Memory", f"{note} Lower is better.", xlabel=xlabel, log=True)


def series(rows, count_field="count"):
    grouped = defaultdict(list)
    for row in rows:
        grouped[(row["allocator"], int(row[count_field]))].append(row)
    counts = sorted({count for _, count in grouped})
    present = [name for name in ALLOCATORS if any(name == alloc for alloc, _ in grouped)]
    present.extend(sorted({alloc for alloc, _ in grouped if alloc not in present}))
    return counts, present, grouped


def points(grouped, allocator, counts, field, scale):
    xs, ys, lows, highs = [], [], [], []
    for count in counts:
        group = grouped.get((allocator, count))
        if not group:
            continue
        values = [float(row[field]) / scale for row in group]
        mid = statistics.median(values)
        low, high = iqr_bounds(values, mid)
        xs.append(count)
        ys.append(mid)
        lows.append(low)
        highs.append(high)
    return xs, ys, lows, highs


def iqr_bounds(values, mid):
    if len(values) < 2:
        return 0.0, 0.0
    q1, _, q3 = statistics.quantiles(values, n=4)
    return max(0.0, mid - q1), max(0.0, q3 - mid)


def scaling_chart(counts, allocators, grouped, field, scale, ylabel, title, subtitle,
                  xlabel="object count", log=False, lines=(), unit=None):
    """One line per allocator against object count. With unit, the legend gives each
    allocator's value at the largest count."""
    fig, ax = chart(title, subtitle)
    top = format_count(counts[-1])
    for allocator in allocators:
        xs, ys, lows, highs = points(grouped, allocator, counts, field, scale)
        if not xs:
            continue
        label = f"{allocator}  ({ys[-1]:,.0f} {unit} at {top})" if unit else allocator
        ax.errorbar(xs, ys, yerr=[lows, highs], label=label, marker=MARKERS.get(allocator, "o"),
                    linewidth=2, capsize=3, markersize=8, **style(allocator))
    for value, label in lines:
        reference_line(ax, value, label)
    ax.set_xscale("log")
    if log:
        log_y(ax)
    ax.set_xticks(counts, [format_count(count) for count in counts])
    ax.xaxis.set_minor_locator(plt.NullLocator())
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(True, which="major", alpha=0.3)
    ax.legend(fontsize=10)
    return fig




def trace_series(paths, tables):
    groups = defaultdict(list)
    for path, rows in zip(paths, tables):
        keys = sorted({(row.get("mode", "untagged"), row["allocator"]) for row in rows})
        for mode, allocator in keys:
            picked = [r for r in rows if r.get("mode", "untagged") == mode and r["allocator"] == allocator]
            groups[(mode, allocator)].append((path, picked))
    found_series = []
    for (mode, allocator), sources in groups.items():
        trials = defaultdict(dict)
        for path, rows in sources:
            for row in rows:
                frame = int(row["frame"])
                trial = trials[(str(path), row["trial"])]
                if frame in trial:
                    raise ValueError(f"Duplicate frame {frame} in {path}, trial {row['trial']}")
                trial[frame] = row
        reference = next(iter(trials.values()))
        xs = sorted(reference)

        def state(row):
            if mode.startswith("basic"):
                score = ()
            elif mode.startswith("pokemon-"):
                score = (int(row["wins"]), int(row["catches"]))
            elif mode.startswith("fight-"):
                score = (int(row["knight_hp"]), int(row["boss_hp"]))
            else:
                score = (int(row["score_left"]), int(row["score_right"]))
            return (int(row["live"]), score)

        for trial in trials.values():
            if sorted(trial) != xs or any(state(trial[x]) != state(reference[x]) for x in xs):
                raise ValueError(f"{mode}/{allocator}: traces contain different workloads. "
                                 "Plot each particle load or session separately.")

        def median(column, scale=1):
            return [statistics.median(int(t[x][column]) for t in trials.values()) / scale for x in xs]

        found = {
            "mode": mode, "allocator": allocator, "frames": xs, "trials": len(trials),
            "step_us": median("step_ns", 1e3),
            "live": [state(reference[x])[0] for x in xs],
            "reserved_kb": median("reserved_bytes", 1e3),
            "score": [state(reference[x])[1] for x in xs],
        }
        if all(name in reference[xs[0]] for name in TRACE_MEMORY):
            found["rss_mb"] = median("rss_bytes", 1e6)
        # Frame time as a player sees it: the step plus drawing it, where the trace drew.
        drawn = "draw_ns" in reference[xs[0]] and any(int(reference[x]["draw_ns"]) for x in xs)
        found["drawn"] = drawn
        found["frame_us"] = [
            statistics.median(int(t[x]["step_ns"]) + (int(t[x]["draw_ns"]) if drawn else 0)
                              for t in trials.values()) / 1e3
            for x in xs
        ]
        found_series.append(found)
    mode_order = {name: i for i, name in enumerate(MODES)}
    alloc_order = {name: i for i, name in enumerate(ALLOCATORS)}
    found_series.sort(key=lambda s: (mode_order.get(s["mode"], len(mode_order)),
                                     alloc_order.get(s["allocator"], len(alloc_order)), s["allocator"]))
    return found_series


def by_mode(traces):
    modes = list(dict.fromkeys(s["mode"] for s in traces))
    return [(mode, [s for s in traces if s["mode"] == mode]) for mode in modes]


def rolling_median(values, window):
    half = window // 2
    return [statistics.median(values[max(0, i - half): i + half + 1]) for i in range(len(values))]


def rolling_min(values, window):
    half = window // 2
    return [min(values[max(0, i - half): i + half + 1]) for i in range(len(values))]


def fps(frame_us):
    return [1e6 / max(us, 1e-3) for us in frame_us]


def frame_unit(mode):
    return "turn" if mode.startswith("pokemon-") else "frame"


def session_summary(mode, reference):
    final = reference["score"][-1]
    frames = len(reference["frames"])
    if mode.startswith("basic"):
        return f"{frames} frames"
    if mode.startswith("pokemon-"):
        return f"{frames} turns, {final[0]} wins, {final[1]} catches"
    if mode.startswith("fight-"):
        return f"{frames} frames, knight {final[0]} / boss {final[1]} hearts"
    return f"{frames} frames, final {final[0]}:{final[1]}"


# (chart name, title, y label, y scale)
TRACE_METRICS = [
    ("step", "Step Time", f"step time (µs), {SMOOTH_FRAMES}-step rolling median", "log"),
    ("live", "Live Particles", "live particles", "linear"),
    ("reserved", "Reserved Memory", "allocator reserved (KB)", "linear"),
]


def trace_charts(traces):
    """Step time, live particles, and reserved memory against frame, one chart per game.
    Dotted lines mark scoring events when there are few enough to read."""
    groups = by_mode(traces)
    for mode, column in groups:
        reference = column[0]
        events = [frame for frame, prev, cur in zip(reference["frames"][1:], reference["score"],
                                                     reference["score"][1:]) if cur != prev]
        event_name = ("wins/catches" if mode.startswith("pokemon-") else
                      "hearts lost or healed" if mode.startswith("fight-") else "points scored")
        trials = {s["trials"] for s in column}
        trial_note = f", median of {min(trials)} trials" if len(trials) == 1 and min(trials) > 1 else ""
        smooth = mode.startswith("pokemon-")
        for name, title, ylabel, scale in TRACE_METRICS:
            fig, ax = chart(f"{GAME_TITLES.get(mode, mode)}: {title}",
                            session_summary(mode, reference) + trial_note)
            for s in column:
                ys = {"step": rolling_median(s["step_us"], SMOOTH_FRAMES), "live": s["live"],
                      "reserved": s["reserved_kb"]}[name]
                if smooth and name != "step":
                    ys = rolling_median(ys, SMOOTH_FRAMES)
                ax.plot(s["frames"], ys, linewidth=2, label=s["allocator"], **style(s["allocator"]))
            show_events = 0 < len(events) <= 40
            for frame in events if show_events else []:
                ax.axvline(frame, color="0.75", linewidth=0.7, linestyle=":")
            if scale == "log":
                log_y(ax)
            ax.set_ylabel(ylabel + (f", {SMOOTH_FRAMES}-turn rolling median" if smooth and name != "step" else ""))
            unit = frame_unit(mode)
            ax.set_xlabel(f"{unit} (dotted lines: {event_name})" if show_events else unit)
            ax.grid(True, alpha=0.3)
            ax.legend(fontsize=10)
            slug = SLUGS.get(mode, mode)
            yield (f"{slug}-{name}" if len(groups) > 1 else name), fig


# (chart name, title, y label, y scale)
FRAME_METRICS = [
    ("fps", "Frames per Second", "FPS (rolling median, higher is better)", "log"),
    ("low-fps", "Lowest FPS", "lowest FPS (rolling min, higher is better)", "log"),
    ("reserved", "Allocator Reserved Memory", "allocator reserved (MB)", "linear"),
    ("rss", "Process Memory", "process RSS (MB), current, not peak", "linear"),
]


def frame_metric_values(s, name, window):
    if name == "fps":
        return rolling_median(fps(s["frame_us"]), window)
    if name == "low-fps":
        return rolling_min(fps(s["frame_us"]), window)
    if name == "reserved":
        return [kb / 1e3 for kb in s["reserved_kb"]]
    return s["rss_mb"]


def frame_metric_charts(traces, note=None):
    """FPS, lowest FPS, reserved memory, and RSS against frame: one chart per game and metric."""
    stale = sorted({s["mode"] for s in traces if "rss_mb" not in s})
    if stale:
        raise ValueError(f"{', '.join(stale)} traces lack {', '.join(TRACE_MEMORY)}; "
                         "re-run them with the current binaries")
    for mode, column in by_mode(traces):
        frames = column[0]["frames"]
        window = max(1, len(frames) // 60)
        peak = max(max(s["live"]) for s in column)
        drawing = "game logic + drawing" if all(s["drawn"] for s in column) else "game logic only (no renderer)"
        subtitle = f"{len(frames)} {frame_unit(mode)}s, peak {peak:,} live. FPS: {drawing}."
        if note:
            subtitle = f"{note}\n{subtitle}"
        for name, title, ylabel, scale in FRAME_METRICS:
            fig, ax = chart(f"{GAME_TITLES.get(mode, mode)}: {title}", subtitle)
            for s in column:
                label = s["allocator"]
                if name == "fps":
                    steps = s["frame_us"]
                    p99 = statistics.quantiles(steps, n=100)[98] if len(steps) >= 2 else steps[0]
                    average = len(steps) * 1e6 / sum(steps)
                    label = f"{label}: avg {average:,.0f} fps, 1% low {1e6 / p99:,.0f} fps"
                ax.plot(frames, frame_metric_values(s, name, window), linewidth=2, label=label,
                        **style(s["allocator"]))
            if scale == "log":
                log_y(ax)
            if name in ("fps", "low-fps"):
                reference_line(ax, 60, "60 fps")
            ax.set_ylabel(ylabel)
            ax.set_xlabel("frame (0 = spawn, last = teardown)" if mode.startswith("basic") else frame_unit(mode))
            ax.grid(True, alpha=0.3)
            ax.legend(fontsize=10)
            yield f"{name}-{SLUGS.get(mode, mode)}", fig




def print_trace_table(traces) -> None:
    print(f"{'mode':<13} {'series':<20} {'frames':>7} {'trials':>6} {'median µs':>10} "
          f"{'p99 µs':>8} {'max µs':>8} {'peak live':>10} {'peak KB':>9}")
    for s in traces:
        steps = s["step_us"]
        p99 = statistics.quantiles(steps, n=100)[98] if len(steps) >= 2 else steps[0]
        print(f"{s['mode']:<13} {s['allocator']:<20} {len(steps):>7} {s['trials']:>6} "
              f"{statistics.median(steps):>10.2f} {p99:>8.2f} {max(steps):>8.2f} "
              f"{max(s['live']):>10} {max(s['reserved_kb']):>9.1f}")


def print_per_particle(counts, allocators, grouped) -> None:
    print(f"{'allocator':<9} {'count':>9} {'peak live':>10} {'RSS B/particle':>15} {'reserved B/particle':>20}")
    for count in counts:
        for allocator in allocators:
            group = grouped.get((allocator, count))
            if not group:
                continue
            rss = statistics.median(float(row["rss_per_particle"]) for row in group)
            reserved = statistics.median(int(row["reserved_bytes"]) / int(row["peak_live"]) for row in group)
            print(f"{allocator:<9} {count:>9} {group[0]['peak_live']:>10} {rss:>15.1f} {reserved:>20.1f}")


def print_table(counts, allocators, grouped, time_field="total_ns", time_header="total ms", scale=1e6) -> None:
    print(f"{'allocator':<9} {'count':>9} {time_header:>10} {'peak RSS MB':>12} {'trials':>7}")
    for count in counts:
        for allocator in allocators:
            group = grouped.get((allocator, count))
            if not group:
                continue
            time = statistics.median(float(row[time_field]) for row in group) / scale
            peak_mb = statistics.median(int(row["peak_rss_bytes"]) for row in group) / 1e6
            print(f"{allocator:<9} {count:>9} {time:>10.2f} {peak_mb:>12.2f} {len(group):>7}")


if __name__ == "__main__":
    main()
