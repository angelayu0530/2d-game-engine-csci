#!/usr/bin/env python3
"""Which allocator does each game favor? Eight charts from bench.py's trace CSVs.

1. <stem>-percentiles-<count>.png  frame time at each percentile (how bad slow frames get)
2. <stem>-tradeoff-<count>.png     typical frame time against median RSS
3. <stem>-boxplot-<count>.png      box and whisker of every frame time
4. <stem>-breakdown-<count>.png    stacked bars: average frame time split into update and drawing
5. <stem>-memory-<count>.png       dumbbells: allocator-reserved and process memory per particle
6. <stem>-budget.png               bars: share of frames that miss 60 fps
7. <stem>-faults-<count>.png       lollipops: page faults during the game steps
8. <stem>-scorecard.png            winning allocator per game, metric, and particle count

Each file in <trace-dir>/<count>/ named <game>-<allocator>[-run<n>].csv is one run.
Metrics are computed per run; charts show the median across runs.
"""

import argparse
import math
import re
import statistics
import sys
from pathlib import Path

from plot import ALLOCATORS, COLORS, GRID_TITLES, LINESTYLES, MARKERS, MODES, PARTICLE_BYTES, ROOT, load_rows, plt

from matplotlib.colors import to_rgba
from matplotlib.patches import Patch, Rectangle

DEFAULT_COUNTS = ["10k", "100k", "1M", "5M"]
FRAME_BUDGET_MS = 1000 / 60
BOX_ALPHA = 0.3
GAMES = ["basic", "pong", "pokemon", "fight"]
TITLES = dict(zip(GAMES, (GRID_TITLES[m] for m in ("basic", "cpu-vs-cpu", "pokemon-auto", "fight-replay"))))
RUN_NAME = re.compile(rf"({'|'.join(GAMES)})-({'|'.join(ALLOCATORS)})(-run\d+)?\.csv")
# Percentiles drawn, evenly spaced by -log10(share of slower frames) so the tail gets room.
PERCENTILES = [50 + i for i in range(41)] + [91, 92, 93, 94, 95, 96, 97, 98, 98.5, 99, 99.3, 99.5, 99.7, 99.8]
PERCENTILE_TICKS = [50, 75, 90, 95, 99, 99.8]
# (key, column title, higher is better)
METRICS = [("fps", "Typical FPS", True), ("low_fps", "1% low FPS", True), ("rss_mb", "Median RSS", False)]
# A lead smaller than this over the runner-up is reported as a tie.
TIE_MARGIN = 0.05
TIE_COLOR = "#e4e4e4"
# Heap is drawn first and largest, so it stays visible under a point that lands on it.
MARKER_SIZES = {"heap": 17, "pool": 12, "arena": 12}
SERIF = {"fontfamily": "serif"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--trace-dir", type=Path, default=ROOT / "results" / "traces")
    parser.add_argument("--counts", nargs="+",
                        help="folders under --trace-dir, smallest first (default: whichever of "
                             f"{', '.join(DEFAULT_COUNTS)} exist)")
    parser.add_argument("--detail", nargs="+",
                        help="counts that get charts 1 to 5 and 7, and the panels of chart 6 (default: 1M and larger, else the last count)")
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "bench", help="output path stem")
    args = parser.parse_args()
    counts = args.counts or [c for c in DEFAULT_COUNTS if (args.trace_dir / c).is_dir()] or DEFAULT_COUNTS
    detail = args.detail or [c for c in counts if c.endswith("M")] or counts[-1:]
    if not set(detail) <= set(counts):
        parser.error("--detail must be among --counts")
    try:
        data = {count: load_count(args.trace_dir / count) for count in counts}
    except ValueError as error:
        sys.exit(str(error))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    outputs = []

    def target(name):
        outputs.append(args.out.with_name(f"{args.out.name}-{name}.png"))
        return outputs[-1]

    for count in detail:
        plot_percentiles(data[count], count, target(f"percentiles-{count}"))
        plot_tradeoff(data[count], count, target(f"tradeoff-{count}"))
        plot_boxes(data[count], count, target(f"boxplot-{count}"))
        plot_breakdown(data[count], count, target(f"breakdown-{count}"))
        plot_memory(data[count], count, target(f"memory-{count}"))
        plot_faults(data[count], count, target(f"faults-{count}"))
    plot_budget({count: data[count] for count in detail}, target("budget"))
    plot_scorecard(data, target("scorecard"))
    print_scorecard(data)
    for out in outputs:
        print(f"wrote {out}", file=sys.stderr)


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
        "over_budget": 100 * sum(ms > FRAME_BUDGET_MS for ms in frame_ms) / len(frame_ms),
        "reserved_per_particle": max(int(r["reserved_bytes"]) for r in rows) / peak_live,
        "rss_per_particle": max(int(r["rss_bytes"]) for r in rows) / peak_live,
        "faults": sum(int(r["minor_faults"]) for r in rows),
        "frames_ms": frame_ms,
        "percentiles": [cuts[round(p * 10) - 1] for p in PERCENTILES],
        "frame_ms": statistics.median(frame_ms),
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


def style(allocator):
    return {"color": COLORS[allocator], "linestyle": LINESTYLES[allocator]}


def legend_handles():
    return [plt.Line2D([], [], label=a, marker=MARKERS[a], markersize=6, linewidth=1.8, **style(a))
            for a in ALLOCATORS]


def panels(games, title, subtitle, handles=None):
    fig, axes = plt.subplots(1, len(games), figsize=(13.333, 5.6), squeeze=False, layout="constrained")
    fig.suptitle(f"{title}\n" + "\n" * subtitle.count("\n"), fontsize=24, **SERIF)
    fig.text(0.5, 0.905, subtitle, ha="center", va="top", fontsize=11.5, color="0.3")
    fig.legend(handles=handles or legend_handles(), loc="outside lower center", ncols=len(handles or ALLOCATORS),
               fontsize=11, frameon=False, handlelength=3.2)
    return fig, axes[0]


def save(fig, out: Path) -> None:
    fig.savefig(out, dpi=180)
    plt.close(fig)


def plot_percentiles(games, count, out: Path) -> None:
    fig, axes = panels(games, "How Slow Do the Slow Frames Get?",
                       f"{count} target particles, {run_note([games])}. Lower is better. "
                       "A steep climb on the right means stutter. Each game has its own scale.")
    spread = lambda p: -math.log10(1 - p / 100)
    xs = [spread(p) for p in PERCENTILES]
    for ax, (game, allocators) in zip(axes, games.items()):
        highest = 0
        for allocator, runs in allocators.items():
            ys = [statistics.median(values) for values in zip(*(r["percentiles"] for r in runs))]
            highest = max(highest, *ys)
            ax.plot(xs, ys, linewidth=1.8, marker=MARKERS[allocator], markersize=5.5,
                    markevery=[PERCENTILES.index(p) for p in PERCENTILE_TICKS], **style(allocator))
        ax.set_title(TITLES[game], fontsize=13)
        ax.set_xticks([spread(p) for p in PERCENTILE_TICKS], [f"p{p:g}" for p in PERCENTILE_TICKS], fontsize=8.5)
        ax.set_ylim(0, max(highest, 1000 / 60) * 1.12)
        ax.axhline(1000 / 60, color="0.35", linewidth=1, linestyle=":")
        ax.annotate("16.7 ms (60 fps)", (0.02, 1000 / 60), xycoords=("axes fraction", "data"),
                    xytext=(0, -11), textcoords="offset points", fontsize=8, color="0.3")
        ax.grid(True, alpha=0.3)
        ax.set_xlabel("frame percentile")
    axes[0].set_ylabel("frame time (ms)")
    save(fig, out)


def plot_tradeoff(games, count, out: Path) -> None:
    fig, axes = panels(games, "Speed vs. Memory Trade-off",
                       f"{count} target particles, {run_note([games])}; bars span the lowest to highest run. "
                       "Lower left is better.")
    for ax, (game, allocators) in zip(axes, games.items()):
        values = []
        for allocator, runs in allocators.items():
            x, y = median_of(runs, "rss_mb"), median_of(runs, "frame_ms")
            xerr = [[x - min(r["rss_mb"] for r in runs)], [max(r["rss_mb"] for r in runs) - x]]
            yerr = [[y - min(r["frame_ms"] for r in runs)], [max(r["frame_ms"] for r in runs) - y]]
            ax.errorbar(x, y, xerr=xerr, yerr=yerr, color=COLORS[allocator], marker=MARKERS[allocator],
                        markersize=MARKER_SIZES[allocator], markeredgecolor="white", markeredgewidth=1.2,
                        capsize=3, linestyle="none")
            values.append(f"{allocator:<5} {y:5.2f} ms {x:4.0f} MB")
        ax.set_title(TITLES[game], fontsize=13)
        # Both axes start at zero so a distance is not exaggerated by a cropped scale.
        ax.set_xlim(0, max(r["rss_mb"] for runs in allocators.values() for r in runs) * 1.12)
        ax.set_ylim(0, max(r["frame_ms"] for runs in allocators.values() for r in runs) * 1.15)
        ax.xaxis.set_major_locator(plt.MaxNLocator(5))
        ax.grid(True, alpha=0.3)
        # The values are part of the axis label, so the layout keeps them clear of points and legend.
        ax.set_xlabel("\n".join(["median RSS (MB)", "", *values]), fontsize=9, family="monospace")
    axes[0].set_ylabel("typical (median) frame time (ms)")
    save(fig, out)


def plot_boxes(games, count, out: Path) -> None:
    handles = [Patch(facecolor=to_rgba(COLORS[a], BOX_ALPHA), edgecolor=COLORS[a], linestyle=LINESTYLES[a],
                     linewidth=1.8, label=a) for a in ALLOCATORS]
    handles.append(plt.Line2D([], [], color="0.25", marker="x", linestyle="none", markersize=7,
                              label="worst frame (median across runs)"))
    runs_each = run_note([games]).replace("median of ", "").replace("median across runs", "all runs")
    fig, axes = panels(games, "Frame Time Spread",
                       f"{count} target particles, every frame from {runs_each}. Box: middle half of frames; "
                       "black line: median; whiskers: 1st to 99th percentile.\nLower and shorter is better. "
                       "Each game has its own scale.", handles)
    for ax, (game, allocators) in zip(axes, games.items()):
        highest = 1000 / 60
        for position, (allocator, runs) in enumerate(allocators.items()):
            pooled = [ms for run in runs for ms in run["frames_ms"]]
            boxes = ax.boxplot([pooled], positions=[position], widths=0.62, whis=(1, 99), showfliers=False,
                               patch_artist=True, medianprops={"color": "black", "linewidth": 2})
            line = {"edgecolor": COLORS[allocator], "linestyle": LINESTYLES[allocator], "linewidth": 1.8}
            boxes["boxes"][0].set(facecolor=to_rgba(COLORS[allocator], BOX_ALPHA), **line)
            for part in boxes["whiskers"] + boxes["caps"]:
                part.set(color=COLORS[allocator], linewidth=1.6)
            worst = statistics.median(max(run["frames_ms"]) for run in runs)
            ax.plot(position, worst, color=COLORS[allocator], marker="x", markersize=8, markeredgewidth=2,
                    linestyle="none")
            ax.annotate(f"{worst:.0f}" if worst >= 10 else f"{worst:.1f}", (position, worst), xytext=(0, 7),
                        textcoords="offset points", ha="center", fontsize=8.5, color="0.2")
            highest = max(highest, worst)
        ax.set_title(TITLES[game], fontsize=13)
        ax.set_xticks(range(len(allocators)), list(allocators), fontsize=10)
        ax.set_xlim(-0.6, len(allocators) - 0.4)
        ax.set_ylim(0, highest * 1.12)
        ax.axhline(1000 / 60, color="0.35", linewidth=1, linestyle=":")
        ax.annotate("16.7 ms (60 fps)", (0.02, 1000 / 60), xycoords=("axes fraction", "data"),
                    xytext=(0, 3), textcoords="offset points", fontsize=8, color="0.3")
        ax.grid(True, axis="y", alpha=0.3)
    axes[0].set_ylabel("frame time (ms)")
    save(fig, out)


def bar_style(allocator, alpha=1.0):
    return {"facecolor": to_rgba(COLORS[allocator], alpha), "edgecolor": COLORS[allocator],
            "linestyle": LINESTYLES[allocator], "linewidth": 1.8}


def plot_breakdown(games, count, out: Path) -> None:
    handles = [Patch(facecolor="0.35", edgecolor="0.35", label="update: game logic and particles (solid)"),
               Patch(facecolor=to_rgba("0.35", BOX_ALPHA), edgecolor="0.35", hatch="///",
                     label="drawing (striped)")]
    fig, axes = panels(games, "Where Does the Frame Time Go?",
                       f"{count} target particles, average frame, {run_note([games]).replace('median of', 'mean of')}. "
                       "Shorter is better. Each game has its own scale.", handles)
    for ax, (game, allocators) in zip(axes, games.items()):
        tallest = 0
        for position, (allocator, runs) in enumerate(allocators.items()):
            # Means, unlike medians, add up to the mean of the whole frame.
            update = statistics.fmean(r["update_ms"] for r in runs)
            draw = statistics.fmean(r["draw_ms"] for r in runs)
            ax.bar(position, update, width=0.65, color=COLORS[allocator])
            ax.bar(position, draw, bottom=update, width=0.65, hatch="///", **bar_style(allocator, BOX_ALPHA))
            total = update + draw
            ax.annotate(f"{total:.1f}", (position, total), xytext=(0, 3), textcoords="offset points",
                        ha="center", fontsize=10, fontweight="bold")
            tallest = max(tallest, total)
        ax.set_title(TITLES[game] + ("\n(no drawing)" if game == "basic" else ""), fontsize=12)
        ax.set_xticks(range(len(allocators)), list(allocators), fontsize=10)
        ax.set_ylim(0, tallest * 1.14)
        ax.grid(True, axis="y", alpha=0.3)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("average frame time (ms)")
    save(fig, out)


def plot_memory(games, count, out: Path) -> None:
    handles = [plt.Line2D([], [], color="0.35", marker="o", markerfacecolor="white", linestyle="none",
                          markersize=9, label="reserved by the allocator (first number)"),
               plt.Line2D([], [], color="0.35", marker="o", linestyle="none", markersize=9,
                          label="whole process, RSS (second number)"),
               plt.Line2D([], [], color="0.35", linestyle=":", label=f"one particle ({PARTICLE_BYTES} B)")]
    fig, axes = panels(games, "How Much Memory Does Each Particle Really Cost?",
                       f"{count} target particles, peak bytes per peak live particle, {run_note([games])}. "
                       "Further left is better.\nHeap counts only live particles as reserved, so its overhead shows up in RSS.", handles)
    widest = max(median_of(runs, key) for allocators in games.values() for runs in allocators.values()
                 for key in ("reserved_per_particle", "rss_per_particle"))
    for ax, (game, allocators) in zip(axes, games.items()):
        for row, (allocator, runs) in enumerate(allocators.items()):
            reserved = median_of(runs, "reserved_per_particle")
            rss = median_of(runs, "rss_per_particle")
            ax.plot([reserved, rss], [row, row], color=COLORS[allocator], linestyle=LINESTYLES[allocator],
                    linewidth=3)
            for x, face in ((reserved, "white"), (rss, COLORS[allocator])):
                ax.plot(x, row, marker=MARKERS[allocator], markersize=11, color=COLORS[allocator],
                        markerfacecolor=face, markeredgewidth=2, linestyle="none")
            # Starts at the left marker, so it never runs off the panel.
            ax.annotate(f"{reserved:.0f} / {rss:.0f} B", (min(reserved, rss), row), xytext=(-5, 12),
                        textcoords="offset points", ha="left", fontsize=10, color="0.1",
                        bbox={"facecolor": "white", "edgecolor": "none", "pad": 1})
        ax.axvline(PARTICLE_BYTES, color="0.35", linewidth=1, linestyle=":")
        ax.set_title(TITLES[game], fontsize=13)
        ax.set_yticks(range(len(allocators)), list(allocators) if ax is axes[0] else [""] * len(allocators),
                      fontsize=11)
        ax.set_ylim(len(allocators) - 0.5, -0.6)
        # One shared scale, so games can be compared with each other.
        ax.set_xlim(0, widest * 1.14)
        ax.grid(True, axis="x", alpha=0.3)
        ax.set_xlabel("bytes per particle")
    save(fig, out)


def plot_budget(data, out: Path) -> None:
    fig, axes = plt.subplots(len(data), 1, figsize=(13.333, 3.1 * len(data) + 1.6), squeeze=False, sharex=True,
                             layout="constrained")
    fig.suptitle("How Often Does Each Game Miss 60 FPS?\n", fontsize=24, **SERIF)
    fig.text(0.5, 1 - 0.62 / fig.get_figheight(), f"Share of frames slower than 16.7 ms, {run_note(data.values())}. "
             "Lower is better.", ha="center", va="top", fontsize=11.5, color="0.3")
    games = [g for g in GAMES if any(g in found for found in data.values())]
    width = 0.26
    for ax, (count, found) in zip(axes[:, 0], data.items()):
        for x, game in enumerate(games):
            for index, (allocator, runs) in enumerate(found.get(game, {}).items()):
                share = median_of(runs, "over_budget")
                at = x + (index - 1) * width
                ax.bar(at, share, width=width * 0.88, **bar_style(allocator, 0.75))
                label = f"{share:.0f}%" if share == 0 or share >= 1 else "<1%"
                ax.annotate(label, (at, share), xytext=(0, 3), textcoords="offset points", ha="center",
                            fontsize=10)
        ax.set_title(f"{count} target particles", fontsize=13)
        ax.set_ylim(0, 115)
        ax.set_yticks(range(0, 101, 25))
        ax.set_ylabel("frames over budget (%)")
        ax.grid(True, axis="y", alpha=0.3)
        ax.set_axisbelow(True)
    axes[-1, 0].set_xticks(range(len(games)), [TITLES[g] for g in games], fontsize=11)
    fig.legend(handles=[Patch(label=a, **bar_style(a, 0.75)) for a in ALLOCATORS], loc="outside lower center",
               ncols=len(ALLOCATORS), fontsize=11, frameon=False, handlelength=3.2)
    save(fig, out)


def plot_faults(games, count, out: Path) -> None:
    fig, axes = panels(games, "Page Faults: How Often Is Fresh Memory Touched?",
                       f"{count} target particles, minor page faults counted during game steps, "
                       f"{run_note([games])}. Lower is better. Each game has its own scale.")
    for ax, (game, allocators) in zip(axes, games.items()):
        tallest = 0
        for position, (allocator, runs) in enumerate(allocators.items()):
            faults = median_of(runs, "faults")
            ax.vlines(position, 0, faults, color=COLORS[allocator], linestyle=LINESTYLES[allocator], linewidth=4)
            ax.plot(position, faults, color=COLORS[allocator], marker=MARKERS[allocator], markersize=14,
                    linestyle="none")
            ax.annotate(f"{faults:,.0f}", (position, faults), xytext=(0, 11), textcoords="offset points",
                        ha="center", fontsize=10, fontweight="bold")
            tallest = max(tallest, faults)
        ax.set_title(TITLES[game], fontsize=13)
        ax.set_xticks(range(len(allocators)), list(allocators), fontsize=10)
        ax.set_xlim(-0.6, len(allocators) - 0.4)
        ax.set_ylim(0, tallest * 1.18)
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.grid(True, axis="y", alpha=0.3)
        ax.set_axisbelow(True)
    axes[0].set_ylabel("page faults per run")
    save(fig, out)


def winner(allocators, key, higher):
    """(allocator or None for a tie, leader, fractional lead over the runner-up)."""
    ranked = sorted(((median_of(runs, key), a) for a, runs in allocators.items()), reverse=higher)
    (best, leader), (second, _) = ranked[0], ranked[1]
    lead = best / second - 1 if higher else 1 - best / second
    return (leader if lead >= TIE_MARGIN else None), leader, lead


def plot_scorecard(data, out: Path) -> None:
    if any(len(allocators) < 2 for games in data.values() for allocators in games.values()):
        sys.exit("the scorecard needs at least two allocators per game")
    games = [g for g in GAMES if any(g in found for found in data.values())]
    # Four counts need a wider figure to keep the cell text apart.
    fig, axes = plt.subplots(1, len(data), figsize=(max(13.333, 4.2 * len(data)), 6.2), squeeze=False)
    fig.subplots_adjust(left=0.155, right=0.985, top=0.73, bottom=0.13, wspace=0.06)
    fig.suptitle("Which Allocator Does Each Game Favor?", fontsize=24, **SERIF)
    fig.text(0.5, 0.875, f"Winner by metric, {run_note(data.values())}. The percentage is the lead over the "
             f"runner-up; under {TIE_MARGIN:.0%} counts as a tie.", ha="center", fontsize=11.5, color="0.3")
    for col, (ax, (count, found)) in enumerate(zip(axes[0], data.items())):
        for row, game in enumerate(games):
            for x, (key, _, higher) in enumerate(METRICS):
                if game not in found:
                    continue
                won, leader, lead = winner(found[game], key, higher)
                ax.add_patch(Rectangle((x, row), 1, 1, facecolor=COLORS[won] if won else TIE_COLOR,
                                       edgecolor="white", linewidth=3))
                text = f"{won}\n+{lead:.0%}" if won and higher else f"{won}\n{lead:.0%} less" if won else "tie"
                ink = "white" if won in ("pool", "arena") else "0.1"
                ax.text(x + 0.5, row + 0.5, text, ha="center", va="center", fontsize=10.5, color=ink,
                        fontweight="bold" if won else "normal")
        ax.set_xlim(0, len(METRICS))
        ax.set_ylim(len(games), 0)
        ax.set_title(f"{count} particles", fontsize=13, pad=34)
        ax.xaxis.tick_top()
        ax.set_xticks([i + 0.5 for i in range(len(METRICS))], [m[1] for m in METRICS], fontsize=9)
        ax.set_yticks([i + 0.5 for i in range(len(games))], [TITLES[g] for g in games] if col == 0 else [""] * len(games),
                      fontsize=11)
        ax.tick_params(length=0)
        ax.spines[:].set_visible(False)
    handles = [Patch(facecolor=COLORS[a], label=a) for a in ALLOCATORS] + [Patch(facecolor=TIE_COLOR, label="tie")]
    fig.legend(handles=handles, loc="lower center", ncols=4, fontsize=11, frameon=False, bbox_to_anchor=(0.5, 0.025))
    save(fig, out)


def print_scorecard(data) -> None:
    print(f"{'count':<6} {'game':<8} {'allocator':<9} {'typical fps':>11} {'1% low fps':>11} {'median RSS MB':>14}")
    for count, games in data.items():
        for game, allocators in games.items():
            for allocator, runs in allocators.items():
                print(f"{count:<6} {game:<8} {allocator:<9} {median_of(runs, 'fps'):>11.0f} "
                      f"{median_of(runs, 'low_fps'):>11.0f} {median_of(runs, 'rss_mb'):>14.1f}")


if __name__ == "__main__":
    main()
