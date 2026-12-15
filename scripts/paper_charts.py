"""Cross-game bar charts for the final paper, from the 5M lifetime sweep, in the style of plot.py.

Usage: python3 scripts/paper_charts.py [out-dir]   (default: results/charts/paper)
"""
import csv
import glob
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import load_count, median_of
from plot import COLORS, chart, plt
from matplotlib.colors import to_rgba
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parent.parent / "results" / "traces" / "lifetime" / "5M"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent.parent.parent / "charts" / "paper"
OUT.mkdir(parents=True, exist_ok=True)
GAMES = [("pong", "Pong (CPU vs CPU)"), ("pokemon", "Pokémon (automated)"), ("fight", "Boss fight (replay)")]
ALLOCS = ["heap", "pool", "arena"]
LIGHT = 0.4  # alpha of the second measure in paired bars
W = 0.26
SETUP = "5M target live particles, median of 5 runs."

default = load_count(ROOT / "x1")
short = load_count(ROOT / "x0.25")


def figure(title, note, ylabel, fmt, setup=SETUP):
    fig, ax = chart(title, f"{setup}\n{note}" if note else setup)
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_axisbelow(True)
    ax.set_ylabel(ylabel)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt(v)))
    ax.set_xticks(range(len(GAMES)), [label for _, label in GAMES], fontsize=12)
    ax.tick_params(axis="x", length=0)
    return fig, ax


def legend(ax, extra=(), loc="upper left"):
    handles = [Patch(facecolor=COLORS[a], label=a) for a in ALLOCS] + list(extra)
    ax.legend(handles=handles, fontsize=10, loc=loc)


def label(ax, x, y, text, size=9):
    ax.annotate(text, (x, y), xytext=(0, 3), textcoords="offset points", ha="center", fontsize=size)


def shade_key(dark, light):
    """Two neutral swatches that explain the dark/light pairing."""
    return [Patch(facecolor="0.35", label=dark), Patch(facecolor=to_rgba("0.35", LIGHT), label=light)]


def finish(fig, ax, top, name):
    ax.set_ylim(0, top * 1.15)
    fig.savefig(OUT / f"{name}.png", dpi=200)
    plt.close(fig)


def grouped(data, key, title, note, ylabel, name, fmt, axis_fmt=None, setup=SETUP, legend_loc="upper left"):
    fig, ax = figure(title, note, ylabel, axis_fmt or fmt, setup)
    top = 0
    for i, (g, _) in enumerate(GAMES):
        for j, a in enumerate(ALLOCS):
            v = median_of(data[g][a], key)
            x = i + (j - 1) * W
            ax.bar(x, v, W * 0.9, color=COLORS[a])
            label(ax, x, v, fmt(v))
            top = max(top, v)
    legend(ax, loc=legend_loc)
    finish(fig, ax, top, name)


def paired(values, title, note, ylabel, name, keys, fmt):
    """Per game and allocator: a dark bar and a light bar of the same color."""
    fig, ax = figure(title, note, ylabel, fmt)
    top, h = 0, W * 0.45
    for i, (g, _) in enumerate(GAMES):
        for j, a in enumerate(ALLOCS):
            first, second = values[(g, a)]
            x = i + (j - 1) * W
            ax.bar(x - h / 2, first, h * 0.96, color=COLORS[a])
            ax.bar(x + h / 2, second, h * 0.96, color=to_rgba(COLORS[a], LIGHT))
            label(ax, x - h / 2, first, fmt(first), 8)
            label(ax, x + h / 2, second, fmt(second), 8)
            top = max(top, first, second)
    legend(ax, shade_key(*keys))
    finish(fig, ax, top, name)


def stacked(values, title, note, ylabel, name, keys, fmt):
    """Per game and allocator: dark segment at the bottom, light segment on top, total above."""
    fig, ax = figure(title, note, ylabel, fmt)
    top = 0
    for i, (g, _) in enumerate(GAMES):
        for j, a in enumerate(ALLOCS):
            low, high = values[(g, a)]
            x = i + (j - 1) * W
            ax.bar(x, low, W * 0.9, color=COLORS[a])
            ax.bar(x, high, W * 0.9, bottom=low, color=to_rgba(COLORS[a], LIGHT))
            label(ax, x, low + high, fmt(low + high))
            top = max(top, low + high)
    legend(ax, shade_key(*keys))
    finish(fig, ax, top, name)


def reserved_mb(folder):
    out = {}
    for g, _ in GAMES:
        for a in ALLOCS:
            runs = []
            for p in glob.glob(str(folder / f"{g}-{a}*.csv")):
                with open(p) as f:
                    runs.append(statistics.median(int(r["reserved_bytes"]) for r in csv.DictReader(f)) / 1e6)
            out[(g, a)] = statistics.median(runs)
    return out


whole = lambda v: f"{v:,.0f}"
thousands = lambda v: f"{v / 1000:,.0f}k" if v else "0"

grouped(default, "fps", "Typical FPS by Game and Allocator",
        "Median frame rate over the run. Higher is better.",
        "typical FPS", "final-fps", whole)
grouped(default, "rss_mb", "Median Memory by Game and Allocator",
        "Process resident memory (RSS). Lower is better.",
        "median RSS (MB)", "final-rss", whole)
grouped(short, "rss_mb", "Median Memory at a Quarter of the Default Lifetime",
        "Shorter lifetimes create and free more particles per frame. Lower is better.",
        "median RSS (MB)", "final-rss-short", whole)
grouped(default, "faults", "Page Faults by Game and Allocator",
        "Minor page faults over the whole run. Lower is better.",
        "page faults per run", "final-faults", lambda v: f"{v / 1000:.1f}k", thousands)

reserved = reserved_mb(ROOT / "x1")
paired({(g, a): (reserved[(g, a)], median_of(default[g][a], "rss_mb")) for g, _ in GAMES for a in ALLOCS},
       "Memory Reserved by the Allocator vs. the Whole Process",
       "Dark: memory the allocator holds. Light: the process total (RSS). Lower is better.",
       "memory (MB)", "final-reserved-rss", ("reserved by allocator", "process total (RSS)"), whole)

split = {(g, a): (statistics.fmean(r["update_ms"] for r in default[g][a]),
                  statistics.fmean(r["draw_ms"] for r in default[g][a])) for g, _ in GAMES for a in ALLOCS}
stacked(split, "Where the Frame Time Goes",
        "Update: game logic and particles. Drawing: the same rendering code for every allocator.",
        "average frame time (ms)", "final-breakdown", ("update", "drawing"), whole)
zero = load_count(ROOT.parent.parent / "0")
grouped(zero, "fps", "Baseline Frame Rate with No Particles",
        "The cost of each game alone. The allocators reserve nothing, so they should tie.",
        "typical FPS", "zero-fps", lambda v: f"{v / 1000:.1f}k", thousands,
        setup="0 particles, median of 5 runs.", legend_loc="upper right")
print("ok")
