#!/usr/bin/env python3
"""Which allocator does each game favor? Single-panel charts from bench.py's trace CSVs.

For each detail count, one chart per game in <out-dir>/<count>/:
  boxplot-<game>    box and whisker of every frame time
  memory-<game>     allocator-reserved and process memory per particle
  faults-<game>     page faults during the game steps
  breakdown-<game>  average frame time split into update and drawing
  types-fps-<game>  typical FPS per particle type and allocator
  types-rss-<game>  median RSS per particle type and allocator
For every count, in <out-dir>/:
  scorecard-<count>[-<type>]  winning allocator per game and metric, one chart per particle type

With --lifetime-dir (a sweep from bench.py --lifetimes), only these, in <out-dir>:
  lifetime-fps-<game>  typical FPS against particle lifetime
  lifetime-rss-<game>  median RSS against particle lifetime

All but the types and scorecard charts use the standard 20 B particle.
Each file in <trace-dir>/<count>/ named <game>[-<type>]-<allocator>[-run<n>].csv is one run
(no type suffix for the standard particle). Metrics are computed per run; charts show the
median across runs.
"""

import argparse
import math
import re
import statistics
import sys
from pathlib import Path

from matplotlib.colors import to_rgba
from matplotlib.patches import Patch, Rectangle

from plot import (ALLOCATORS, COLORS, FRAME_BUDGET_MS, GAME_TITLES, LINESTYLES, MARKERS, PARTICLE_BYTES, ROOT,
                  chart, style, load_rows, plt, reference_line, save)

DEFAULT_COUNTS = ["0", "10k", "100k", "1M", "5M"]
BOX_ALPHA = 0.3
# Every particle type, smallest first, with its size in bytes.
PARTICLE_TYPES = {"spark": 8, "standard": PARTICLE_BYTES, "smoke": 48, "debris": 128}
BASE_GAMES = ["basic", "pong", "pokemon", "fight"]
TITLES = {game: GAME_TITLES[mode] for game, mode in
          zip(BASE_GAMES, ("basic", "cpu-vs-cpu", "pokemon-auto", "fight-replay"))}


def game_name(base, particle):
    return base if particle == "standard" else f"{base}-{particle}"


GAMES = [game_name(base, particle) for base in BASE_GAMES for particle in PARTICLE_TYPES]
RUN_NAME = re.compile(rf"({'|'.join(GAMES)})-({'|'.join(ALLOCATORS)})(-run\d+)?\.csv")
# (key, column title, higher is better)
METRICS = [("fps", "Typical FPS", True), ("low_fps", "1% low FPS", True), ("rss_mb", "Median RSS", False)]
# A lead smaller than this over the runner-up is reported as a tie.
TIE_MARGIN = 0.05
TIE_COLOR = "#e4e4e4"
# Default particle lifetime per game, in steps: bench.py's for Pong and Pokemon, and the
# boss fight's embers, which make up most of its particles.
DEFAULT_LIFETIMES = {"pong": (45, 45), "pokemon": (45, 45), "fight": (40, 120)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--trace-dir", type=Path, default=ROOT / "results" / "traces")
    parser.add_argument("--counts", nargs="+",
                        help="folders under --trace-dir, smallest first (default: whichever of "
                             f"{', '.join(DEFAULT_COUNTS)} exist)")
    parser.add_argument("--detail", nargs="+",
                        help="counts that get the per-game charts (default: 1M and larger, else the last count)")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "results" / "charts")
    parser.add_argument("--format", choices=["png", "svg"], default="png")
    parser.add_argument("--lifetime-dir", type=Path,
                        help="a lifetime sweep from bench.py --lifetimes; draws only its charts")
    args = parser.parse_args()
    if args.lifetime_dir:
        write_lifetime_charts(args)
        return
    counts = args.counts or [c for c in DEFAULT_COUNTS if (args.trace_dir / c).is_dir()] or DEFAULT_COUNTS
    detail = args.detail or [c for c in counts if c.endswith("M")] or counts[-1:]
    if not set(detail) <= set(counts):
        parser.error("--detail must be among --counts")
    try:
        data = {count: load_count(args.trace_dir / count) for count in counts}
    except ValueError as error:
        sys.exit(str(error))

    def write(fig, folder, name):
        print(f"wrote {save(fig, folder, name, args.format)}", file=sys.stderr)

    for count in detail:
        everything = data[count]
        games = standard(everything)
        note = run_note([games])
        # One memory scale for every game at this count, so their charts compare.
        widest = max(median_of(runs, key) for allocators in games.values() for runs in allocators.values()
                     for key in ("reserved_per_particle", "rss_per_particle"))
        for game, allocators in games.items():
            folder = args.out_dir / count
            write(plot_box(game, allocators, count, note), folder, f"boxplot-{game}")
            write(plot_memory(game, allocators, count, note, widest), folder, f"memory-{game}")
            write(plot_faults(game, allocators, count, note), folder, f"faults-{game}")
            write(plot_breakdown(game, allocators, count, note), folder, f"breakdown-{game}")
        for base in BASE_GAMES:
            by_type = {p: everything[game_name(base, p)] for p in PARTICLE_TYPES if game_name(base, p) in everything}
            if len(by_type) > 1:
                for key in ("fps", "rss_mb"):
                    name = f"types-{'fps' if key == 'fps' else 'rss'}-{base}"
                    write(plot_types(base, by_type, key, count, run_note([everything])), args.out_dir / count, name)
    for count, everything in data.items():
        # With no particles every type runs the same game, so one scorecard is enough.
        for particle in ["standard"] if count == "0" else PARTICLE_TYPES:
            games = {base: everything[game_name(base, particle)] for base in BASE_GAMES
                     if game_name(base, particle) in everything}
            if games:
                name = f"scorecard-{count}" if particle == "standard" else f"scorecard-{count}-{particle}"
                write(plot_scorecard(games, count, particle, run_note([games])), args.out_dir, name)
    print_scorecard(data)


def write_lifetime_charts(args):
    try:
        sweep = load_lifetimes(args.lifetime_dir)
    except ValueError as error:
        sys.exit(str(error))
    count = args.lifetime_dir.name
    note = run_note(sweep.values())
    for game in DEFAULT_LIFETIMES:
        found = {factor: games[game] for factor, games in sweep.items() if game in games}
        if len(found) < 2:
            continue
        for key, name in (("fps", "fps"), ("rss_mb", "rss")):
            fig = plot_lifetime(game, found, key, count, note)
            print(f"wrote {save(fig, args.out_dir, f'lifetime-{name}-{game}', args.format)}", file=sys.stderr)
    print(f"{'factor':<7} {'game':<8} {'allocator':<9} {'typical fps':>11} {'median RSS MB':>14}")
    for factor, games in sweep.items():
        for game, allocators in games.items():
            for allocator, runs in allocators.items():
                print(f"{factor:<7g} {game:<8} {allocator:<9} {median_of(runs, 'fps'):>11.0f} "
                      f"{median_of(runs, 'rss_mb'):>14.1f}")


def load_lifetimes(folder: Path):
    """{factor: {game: {allocator: [run metrics]}}} from the x<factor> folders of a sweep."""
    found = {}
    for sub in folder.glob("x*"):
        try:
            factor = float(sub.name[1:])
        except ValueError:
            continue
        found[factor] = load_count(sub)
    if len(found) < 2:
        raise ValueError(f"{folder} needs at least two x<factor> folders; run bench.py --lifetimes")
    return dict(sorted(found.items()))


def lifetime_label(game, factor, mean_live):
    low, high = (max(1, round(steps * factor)) for steps in DEFAULT_LIFETIMES[game])
    steps = f"{low}" if low == high else f"{low}–{high}"
    return f"×{factor:g}\n{steps} {'turns' if game == 'pokemon' else 'steps'}\n{format_live(mean_live)} live"


def format_live(n):
    return f"{n / 1e6:.2g}M" if n >= 1e6 else f"{n / 1e3:.3g}k" if n >= 1e3 else f"{n:.0f}"


def plot_lifetime(game, found, key, count, note):
    """One metric against particle lifetime, one line per allocator. The live particle count
    stays the same, so shorter lifetimes mean more particles created and freed each frame."""
    fps = key == "fps"
    resets = {"pong": "Pong clears its particles on every point",
              "pokemon": "Pokémon clears its particles after every battle"}
    caveat = (f" {resets[game]}, so long lifetimes average fewer live (under each lifetime)."
              if game in resets else "")
    fig, ax = chart(f"{'Typical FPS' if fps else 'Median Memory'} vs. Particle Lifetime: {TITLES[game]}",
                    f"{count} target live particles, {note}. Shorter lifetimes create and free more particles "
                    f"per frame.\n{'Higher' if fps else 'Lower'} is better.{caveat}")
    factors = list(found)
    ends = {}
    for allocator in ALLOCATORS:
        ys = [median_of(found[f][allocator], key) for f in factors if allocator in found[f]]
        if len(ys) != len(factors):
            continue
        ax.plot(factors, ys, label=allocator, marker=MARKERS[allocator], markersize=8, linewidth=2,
                **style(allocator))
        ends[allocator] = ys[-1]
    label_line_ends(ax, factors[-1], ends)
    ax.set_xscale("log")
    mean_live = [statistics.median(r["mean_live"] for runs in found[f].values() for r in runs) for f in factors]
    ax.set_xticks(factors, [lifetime_label(game, f, live) for f, live in zip(factors, mean_live)])
    ax.xaxis.set_minor_locator(plt.NullLocator())
    ax.set_xlim(factors[0] / 1.25, factors[-1] * 1.9)
    ax.set_xlabel("particle lifetime (× the game's default)")
    ax.set_ylabel("typical FPS" if fps else "median RSS (MB)")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=10)
    return fig


def label_line_ends(ax, x, ends):
    """Value labels at the right end of each line, pushed apart where they would overlap."""
    low, high = ax.get_ylim()
    gap = (high - low) * 0.045
    placed = []
    for allocator, y in sorted(ends.items(), key=lambda item: item[1]):
        at = max(y, placed[-1] + gap) if placed else y
        placed.append(at)
        ax.annotate(f"{allocator} {y:,.0f}", (x, y), xytext=(x * 1.08, at), textcoords="data",
                    va="center", fontsize=10, color="0.2")


def standard(games):
    """Only the games run with the standard particle."""
    return {game: found for game, found in games.items() if game in BASE_GAMES}


def load_count(folder: Path):
    """{game: {allocator: [run metrics]}}; rejects runs that did different work."""
    found = {}
    work = {}
    for path in sorted(folder.glob("*.csv")):
        match = RUN_NAME.fullmatch(path.name)
        if not match:
            continue
        game, allocator = match.group(1), match.group(2)
        rows = load_rows(path)[1]
        signature = [(row["frame"], row["live"]) for row in rows]
        if work.setdefault(game, signature) != signature:
            raise ValueError(f"{path} did different work from other {game} runs; re-run scripts/bench.py")
        found.setdefault(game, {}).setdefault(allocator, []).append(run_metrics(rows))
    if not found:
        raise ValueError(f"no trace CSVs in {folder}; run scripts/bench.py first")
    return {game: {a: found[game][a] for a in ALLOCATORS if a in found[game]} for game in GAMES if game in found}


def run_metrics(rows):
    frame_ms = [(int(r["step_ns"]) + int(r.get("draw_ns") or 0)) / 1e6 for r in rows]
    cuts = statistics.quantiles(frame_ms, n=1000, method="inclusive")
    peak_live = max(int(r["live"]) for r in rows)
    return {
        "update_ms": statistics.fmean(int(r["step_ns"]) for r in rows) / 1e6,
        "draw_ms": statistics.fmean(int(r.get("draw_ns") or 0) for r in rows) / 1e6,
        # Undefined with no particles: count 0 times the scenario alone.
        "reserved_per_particle": max(int(r["reserved_bytes"]) for r in rows) / peak_live if peak_live else math.nan,
        "rss_per_particle": max(int(r["rss_bytes"]) for r in rows) / peak_live if peak_live else math.nan,
        "faults": sum(int(r["minor_faults"]) for r in rows),
        "mean_live": statistics.fmean(int(r["live"]) for r in rows),
        "frames_ms": frame_ms,
        "fps": 1e3 / statistics.median(frame_ms),
        "low_fps": 1e3 / cuts[989],
        "rss_mb": statistics.median(int(r["rss_bytes"]) for r in rows) / 1e6,
    }


def median_of(runs, key):
    return statistics.median(run[key] for run in runs)


def run_note(data) -> str:
    counts = {len(runs) for games in data for allocators in games.values() for runs in allocators.values()}
    if len(counts) != 1:
        return "median across runs"
    count = counts.pop()
    return "1 run" if count == 1 else f"median of {count} runs"


def bar_style(allocator, alpha=1.0):
    return {"facecolor": to_rgba(COLORS[allocator], alpha), "edgecolor": COLORS[allocator],
            "linestyle": LINESTYLES[allocator], "linewidth": 1.8}


def allocator_axis(ax, allocators):
    ax.set_xticks(range(len(allocators)), list(allocators), fontsize=12)
    ax.set_xlim(-0.6, len(allocators) - 0.4)
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_axisbelow(True)


def plot_box(game, allocators, count, note):
    runs_each = note.replace("median of ", "").replace("median across runs", "all runs")
    fig, ax = chart(f"Frame Time Spread: {TITLES[game]}",
                    f"{count} target particles, every frame from {runs_each}. Box: middle half of frames; "
                    "black line: median;\nwhiskers: 1st to 99th percentile; ✕: worst frame (median across runs). "
                    "Lower and shorter is better.")
    highest = FRAME_BUDGET_MS
    for position, (allocator, runs) in enumerate(allocators.items()):
        pooled = [ms for run in runs for ms in run["frames_ms"]]
        boxes = ax.boxplot([pooled], positions=[position], widths=0.55, whis=(1, 99), showfliers=False,
                           patch_artist=True, medianprops={"color": "black", "linewidth": 2})
        boxes["boxes"][0].set(**bar_style(allocator, BOX_ALPHA))
        for part in boxes["whiskers"] + boxes["caps"]:
            part.set(color=COLORS[allocator], linewidth=1.6)
        worst = statistics.median(max(run["frames_ms"]) for run in runs)
        ax.plot(position, worst, color=COLORS[allocator], marker="x", markersize=9, markeredgewidth=2,
                linestyle="none")
        ax.annotate(f"{worst:.0f} ms" if worst >= 10 else f"{worst:.1f} ms", (position, worst), xytext=(10, 0),
                    textcoords="offset points", ha="left", va="center", fontsize=10, color="0.2")
        highest = max(highest, worst)
    allocator_axis(ax, allocators)
    ax.set_ylim(0, highest * 1.12)
    reference_line(ax, FRAME_BUDGET_MS, "16.7 ms (60 fps)")
    ax.set_ylabel("frame time (ms)")
    return fig


def plot_memory(game, allocators, count, note, widest):
    fig, ax = chart(f"Memory per Particle: {TITLES[game]}",
                    f"{count} target particles, peak bytes per peak live particle, {note}. Further left is better.\n"
                    "Heap counts only live particles as reserved, so its overhead shows up in RSS.")
    for row, (allocator, runs) in enumerate(allocators.items()):
        reserved = median_of(runs, "reserved_per_particle")
        rss = median_of(runs, "rss_per_particle")
        ax.plot([reserved, rss], [row, row], color=COLORS[allocator], linestyle=LINESTYLES[allocator], linewidth=3)
        for x, face in ((reserved, "white"), (rss, COLORS[allocator])):
            ax.plot(x, row, marker=MARKERS[allocator], markersize=12, color=COLORS[allocator],
                    markerfacecolor=face, markeredgewidth=2, linestyle="none")
        # Starts at the left marker, so it never runs off the chart.
        ax.annotate(f"{reserved:.0f} B reserved / {rss:.0f} B RSS", (min(reserved, rss), row), xytext=(-5, 13),
                    textcoords="offset points", ha="left", fontsize=10.5, color="0.1",
                    bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
    ax.axvline(PARTICLE_BYTES, color="0.35", linewidth=1, linestyle=":")
    ax.set_yticks(range(len(allocators)), list(allocators), fontsize=12)
    ax.set_ylim(len(allocators) - 0.5, -0.7)
    ax.set_xlim(0, widest * 1.14)
    ax.grid(True, axis="x", alpha=0.3)
    ax.set_xlabel("bytes per particle")
    ax.legend(handles=[
        plt.Line2D([], [], color="0.35", marker="o", markerfacecolor="white", linestyle="none", markersize=9,
                   label="reserved by the allocator"),
        plt.Line2D([], [], color="0.35", marker="o", linestyle="none", markersize=9, label="whole process (RSS)"),
        plt.Line2D([], [], color="0.35", linestyle=":", label=f"one particle ({PARTICLE_BYTES} B)"),
    ], loc="lower right", fontsize=10)
    return fig


def plot_faults(game, allocators, count, note):
    fig, ax = chart(f"Page Faults: {TITLES[game]}",
                    f"{count} target particles, minor page faults during game steps, {note}. "
                    "A fault is the OS supplying fresh memory, not a crash. Lower is better.")
    tallest = 0
    for position, (allocator, runs) in enumerate(allocators.items()):
        faults = median_of(runs, "faults")
        ax.vlines(position, 0, faults, color=COLORS[allocator], linestyle=LINESTYLES[allocator], linewidth=4)
        ax.plot(position, faults, color=COLORS[allocator], marker=MARKERS[allocator], markersize=14,
                linestyle="none")
        ax.annotate(f"{faults:,.0f}", (position, faults), xytext=(0, 11), textcoords="offset points",
                    ha="center", fontsize=11, fontweight="bold")
        tallest = max(tallest, faults)
    allocator_axis(ax, allocators)
    ax.set_ylim(0, max(tallest, 1) * 1.18)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.set_ylabel("page faults per run")
    return fig


def plot_breakdown(game, allocators, count, note):
    fig, ax = chart(f"Where Does the Frame Time Go? {TITLES[game]}",
                    f"{count} target particles, average frame, {note.replace('median of', 'mean of')}. "
                    "Shorter is better." + (" The basic workload has no drawing." if game == "basic" else ""))
    tallest = 0
    for position, (allocator, runs) in enumerate(allocators.items()):
        # Means, unlike medians, add up to the mean of the whole frame.
        update = statistics.fmean(r["update_ms"] for r in runs)
        draw = statistics.fmean(r["draw_ms"] for r in runs)
        ax.bar(position, update, width=0.6, color=COLORS[allocator])
        ax.bar(position, draw, bottom=update, width=0.6, hatch="///", **bar_style(allocator, BOX_ALPHA))
        total = update + draw
        ax.annotate(f"{total:.1f} ms", (position, total), xytext=(0, 3), textcoords="offset points",
                    ha="center", fontsize=11, fontweight="bold")
        tallest = max(tallest, total)
    allocator_axis(ax, allocators)
    ax.set_ylim(0, max(tallest, 1e-3) * 1.14)
    ax.set_ylabel("average frame time (ms)")
    ax.legend(handles=[Patch(facecolor="0.35", edgecolor="0.35", label="update: game logic and particles"),
                       Patch(facecolor=to_rgba("0.35", BOX_ALPHA), edgecolor="0.35", hatch="///", label="drawing")],
              loc="upper left", fontsize=10)
    return fig


def plot_types(base, by_type, key, count, note):
    """One metric for every particle type of one game: a group of bars per type, one bar per allocator."""
    fps = key == "fps"
    fig, ax = chart(f"{'Typical FPS' if fps else 'Median Memory'} by Particle Type: {TITLES[base]}",
                    f"{count} target particles, {note}. " + ("Higher is better." if fps else "Lower is better."))
    width = 0.8 / len(ALLOCATORS)
    for x, (particle, allocators) in enumerate(by_type.items()):
        for index, (allocator, runs) in enumerate(allocators.items()):
            value = median_of(runs, key)
            at = x + (index - (len(ALLOCATORS) - 1) / 2) * width
            ax.bar(at, value, width * 0.9, label=allocator if x == 0 else None, **bar_style(allocator, 0.85))
            ax.annotate(f"{value:,.0f}", (at, value), xytext=(0, 3), textcoords="offset points",
                        ha="center", fontsize=9)
    ax.set_xticks(range(len(by_type)), [f"{p}\n{PARTICLE_TYPES[p]} B" for p in by_type], fontsize=11)
    ax.set_ylim(0, ax.get_ylim()[1] * 1.1)
    ax.set_ylabel("typical FPS" if fps else "median RSS (MB)")
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_axisbelow(True)
    ax.legend(fontsize=10)
    return fig


def winner(allocators, key, higher):
    """(allocator or None for a tie, fractional lead over the runner-up)."""
    ranked = sorted(((median_of(runs, key), a) for a, runs in allocators.items()), reverse=higher)
    (best, leader), (second, _) = ranked[0], ranked[1]
    lead = best / second - 1 if higher else 1 - best / second
    return (leader if lead >= TIE_MARGIN else None), lead


def plot_scorecard(games, count, particle, note):
    if any(len(allocators) < 2 for allocators in games.values()):
        sys.exit("the scorecard needs at least two allocators per game")
    kind = "" if particle == "standard" else f", {particle} ({PARTICLE_TYPES[particle]} B)"
    fig, ax = chart(f"Which Allocator Does Each Game Favor? {count} Particles{kind}",
                    f"Winner by metric, {note}. The percentage is the lead over the runner-up; "
                    f"under {TIE_MARGIN:.0%} counts as a tie.")
    for row, (game, allocators) in enumerate(games.items()):
        for x, (key, _, higher) in enumerate(METRICS):
            won, lead = winner(allocators, key, higher)
            ax.add_patch(Rectangle((x, row), 1, 1, facecolor=COLORS[won] if won else TIE_COLOR,
                                   edgecolor="white", linewidth=4))
            text = f"{won}\n+{lead:.0%}" if won and higher else f"{won}\n{lead:.0%} less" if won else "tie"
            ax.text(x + 0.5, row + 0.5, text, ha="center", va="center", fontsize=13,
                    color="white" if won in ("pool", "arena") else "0.1", fontweight="bold" if won else "normal")
    ax.set_xlim(0, len(METRICS))
    ax.set_ylim(len(games), 0)
    ax.xaxis.tick_top()
    ax.set_xticks([i + 0.5 for i in range(len(METRICS))], [m[1] for m in METRICS], fontsize=12)
    ax.set_yticks([i + 0.5 for i in range(len(games))], [TITLES[g] for g in games], fontsize=12)
    ax.tick_params(length=0)
    ax.spines[:].set_visible(False)
    ax.legend(handles=[Patch(facecolor=COLORS[a], label=a) for a in ALLOCATORS] + [Patch(facecolor=TIE_COLOR, label="tie")],
              loc="upper center", bbox_to_anchor=(0.5, -0.02), ncols=4, fontsize=11)
    return fig


def print_scorecard(data) -> None:
    print(f"{'count':<6} {'game':<14} {'allocator':<9} {'typical fps':>11} {'1% low fps':>11} {'median RSS MB':>14}")
    for count, games in data.items():
        for game, allocators in games.items():
            for allocator, runs in allocators.items():
                print(f"{count:<6} {game:<14} {allocator:<9} {median_of(runs, 'fps'):>11.0f} "
                      f"{median_of(runs, 'low_fps'):>11.0f} {median_of(runs, 'rss_mb'):>14.1f}")


if __name__ == "__main__":
    main()
