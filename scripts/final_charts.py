"""Cross-game bar charts for the final deck, from the 5M lifetime sweep.

Usage: python3 scripts/final_charts.py [out-dir]   (default: results/charts/final)
"""
import csv
import glob
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import load_count, median_of
from plot import COLORS, plt
from matplotlib.colors import to_rgba
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parent.parent / "results" / "traces" / "lifetime" / "5M"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent.parent.parent / "charts" / "final"
OUT.mkdir(parents=True, exist_ok=True)
GAMES = [("pong", "Pong"), ("pokemon", "Pokémon"), ("fight", "Boss Fight")]
ALLOCS = ["heap", "pool", "arena"]
INK, MUTED, GRID = "#222222", "#666666", "#e6e6e6"
LIGHT = 0.4  # alpha of the second measure in paired bars
W = 0.26

plt.rcParams.update({
    "font.family": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
    "font.size": 15, "text.color": INK, "axes.labelcolor": MUTED,
    "xtick.color": INK, "ytick.color": MUTED, "axes.edgecolor": "#bbbbbb",
})

default = load_count(ROOT / "x1")
short = load_count(ROOT / "x0.25")


def figure(ylabel, fmt):
    fig, ax = plt.subplots(figsize=(12, 5.4), layout="constrained")
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.tick_params(axis="y", length=0, labelsize=14)
    ax.tick_params(axis="x", length=0, labelsize=18, pad=8)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.set_axisbelow(True)
    ax.set_ylabel(ylabel, fontsize=15, labelpad=10)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt(v)))
    ax.set_xticks(range(len(GAMES)), [label for _, label in GAMES])
    return fig, ax


def legend(ax, extra=()):
    handles = [Patch(color=COLORS[a], label=a.capitalize()) for a in ALLOCS] + list(extra)
    ax.legend(handles=handles, frameon=False, ncols=len(handles), loc="lower center",
              bbox_to_anchor=(0.5, 1.0), fontsize=15, handlelength=1.2, columnspacing=1.8)


def label(ax, x, y, text, size=13):
    ax.annotate(text, (x, y), xytext=(0, 4), textcoords="offset points", ha="center", fontsize=size, color=INK)


def shade_key(dark, light):
    """Two neutral swatches that explain the dark/light pairing."""
    return [Patch(color="#555555", label=dark), Patch(color=to_rgba("#555555", LIGHT), label=light)]


def grouped(data, key, ylabel, name, fmt, axis_fmt=None):
    fig, ax = figure(ylabel, axis_fmt or fmt)
    top = 0
    for i, (g, _) in enumerate(GAMES):
        for j, a in enumerate(ALLOCS):
            v = median_of(data[g][a], key)
            x = i + (j - 1) * W
            ax.bar(x, v, W * 0.9, color=COLORS[a])
            label(ax, x, v, fmt(v))
            top = max(top, v)
    ax.set_ylim(0, top * 1.12)
    legend(ax)
    fig.savefig(OUT / f"{name}.png", dpi=200)
    plt.close(fig)


def paired(values, ylabel, name, keys, fmt):
    """Per game and allocator: a dark bar and a light bar of the same color."""
    fig, ax = figure(ylabel, fmt)
    top, h = 0, W * 0.45
    for i, (g, _) in enumerate(GAMES):
        for j, a in enumerate(ALLOCS):
            first, second = values[(g, a)]
            x = i + (j - 1) * W
            ax.bar(x - h / 2, first, h * 0.96, color=COLORS[a])
            ax.bar(x + h / 2, second, h * 0.96, color=to_rgba(COLORS[a], LIGHT))
            label(ax, x - h / 2, first, fmt(first), 11)
            label(ax, x + h / 2, second, fmt(second), 11)
            top = max(top, first, second)
    ax.set_ylim(0, top * 1.12)
    legend(ax, shade_key(*keys))
    fig.savefig(OUT / f"{name}.png", dpi=200)
    plt.close(fig)


def stacked(values, ylabel, name, keys, fmt):
    """Per game and allocator: dark segment at the bottom, light segment on top, total above."""
    fig, ax = figure(ylabel, fmt)
    top = 0
    for i, (g, _) in enumerate(GAMES):
        for j, a in enumerate(ALLOCS):
            low, high = values[(g, a)]
            x = i + (j - 1) * W
            ax.bar(x, low, W * 0.9, color=COLORS[a])
            ax.bar(x, high, W * 0.9, bottom=low, color=to_rgba(COLORS[a], LIGHT))
            label(ax, x, low + high, fmt(low + high))
            top = max(top, low + high)
    ax.set_ylim(0, top * 1.12)
    legend(ax, shade_key(*keys))
    fig.savefig(OUT / f"{name}.png", dpi=200)
    plt.close(fig)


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

grouped(default, "fps", "Typical FPS", "final-fps", whole)
grouped(default, "rss_mb", "Memory (MB)", "final-rss", whole)
grouped(short, "rss_mb", "Memory (MB)", "final-rss-short", whole)
grouped(default, "faults", "Page faults per run", "final-faults", lambda v: f"{v / 1000:.1f}k", thousands)

reserved = reserved_mb(ROOT / "x1")
paired({(g, a): (reserved[(g, a)], median_of(default[g][a], "rss_mb")) for g, _ in GAMES for a in ALLOCS},
       "Memory (MB)", "final-reserved-rss", ("Reserved by allocator", "Process total (RSS)"), whole)

split = {(g, a): (statistics.fmean(r["update_ms"] for r in default[g][a]),
                  statistics.fmean(r["draw_ms"] for r in default[g][a])) for g, _ in GAMES for a in ALLOCS}
stacked(split, "Average frame time (ms)", "final-breakdown", ("Update", "Drawing"), whole)
print("ok")
