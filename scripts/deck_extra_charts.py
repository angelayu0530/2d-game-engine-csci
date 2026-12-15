"""Extra charts for the final deck, matching final_charts.py exactly: one panel, categories on
the x-axis, legend centered above, values on the bars, no title inside the chart.

Usage: python3 scripts/deck_extra_charts.py [out-dir]   (default: results/charts/final)
"""
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import load_count, median_of
from plot import COLORS, FRAME_BUDGET_MS, plt
from matplotlib.colors import to_rgba
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parent.parent / "results"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "charts" / "final"
OUT.mkdir(parents=True, exist_ok=True)
GAMES = [("pong", "Pong"), ("pokemon", "Pokémon"), ("fight", "Boss Fight")]
ALLOCS = ["heap", "pool", "arena"]
INK, MUTED, GRID = "#222222", "#666666", "#e6e6e6"
W = 0.26

# Same settings as final_charts.py.
plt.rcParams.update({
    "font.family": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
    "font.size": 15, "text.color": INK, "axes.labelcolor": MUTED,
    "xtick.color": INK, "ytick.color": MUTED, "axes.edgecolor": "#bbbbbb",
})
whole = lambda v: f"{v:,.0f}"


def figure(ylabel, ticks, fmt=whole):
    fig, ax = plt.subplots(figsize=(12, 5.4), layout="constrained")
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.tick_params(axis="y", length=0, labelsize=14)
    ax.tick_params(axis="x", length=0, labelsize=18, pad=8)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.set_axisbelow(True)
    ax.set_ylabel(ylabel, fontsize=15, labelpad=10)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: fmt(v)))
    ax.set_xticks(range(len(ticks)), ticks)
    return fig, ax


def legend(ax, extra=()):
    handles = [Patch(color=COLORS[a], label=a.capitalize()) for a in ALLOCS] + list(extra)
    ax.legend(handles=handles, frameon=False, ncols=len(handles), loc="lower center",
              bbox_to_anchor=(0.5, 1.0), fontsize=15, handlelength=1.2, columnspacing=1.8)


def label(ax, x, y, text, size=13):
    ax.annotate(text, (x, y), xytext=(0, 4), textcoords="offset points", ha="center", fontsize=size, color=INK)


def bars(ax, values, ticks):
    """values[(tick_index, allocator)] -> bar height."""
    top = 0
    for i in range(len(ticks)):
        for j, a in enumerate(ALLOCS):
            v = values[(i, a)]
            x = i + (j - 1) * W
            ax.bar(x, v, W * 0.9, color=COLORS[a])
            label(ax, x, v, whole(v))
            top = max(top, v)
    ax.set_ylim(0, top * 1.12)


def save(fig, name):
    fig.savefig(OUT / f"{name}.png", dpi=200)
    plt.close(fig)


# 1. Frame-time spread: academic box plots (black outlines, whiskers, and markers) in the deck layout.
data = load_count(ROOT / "traces" / "5M")
fig, ax = figure("Frame time (ms)", [name for _, name in GAMES])
top = FRAME_BUDGET_MS
for i, (game, _) in enumerate(GAMES):
    for j, a in enumerate(ALLOCS):
        runs = data[game][a]
        frames = [ms for run in runs for ms in run["frames_ms"]]
        x = i + (j - 1) * W
        box = ax.boxplot([frames], positions=[x], widths=W * 0.8, whis=(1, 99), showfliers=False,
                         patch_artist=True, medianprops={"color": "black", "linewidth": 1.6})
        box["boxes"][0].set(facecolor=to_rgba(COLORS[a], 0.6), edgecolor="black", linewidth=1)
        for part in box["whiskers"] + box["caps"]:
            part.set(color="black", linewidth=1)
        worst = statistics.median(max(run["frames_ms"]) for run in runs)
        ax.plot(x, worst, marker="x", color="black", markersize=7, markeredgewidth=1.4, linestyle="none")
        top = max(top, worst)
ax.axhline(FRAME_BUDGET_MS, color="black", linestyle="--", linewidth=1, dashes=(5, 4))
ax.set_xticks(range(len(GAMES)), [name for _, name in GAMES])
ax.set_xlim(-0.55, len(GAMES) - 0.45)
ax.set_ylim(0, top * 1.08)
legend(ax, [Line2D([], [], color="black", marker="x", linestyle="none", markersize=7, label="Worst frame"),
            Line2D([], [], color="black", linestyle="--", dashes=(5, 4), label="60 FPS")])
save(fig, "final-frame-spread")

# 2. Boss fight memory by particle lifetime.
factors = ["0.25", "0.5", "1", "2", "4"]
ticks = ["×¼", "×½", "×1", "×2", "×4"]
sweep = {f: load_count(ROOT / "traces" / "lifetime" / "5M" / f"x{f}")["fight"] for f in factors}
fig, ax = figure("Memory (MB)", ticks)
bars(ax, {(i, a): median_of(sweep[f][a], "rss_mb") for i, f in enumerate(factors) for a in ALLOCS}, ticks)
legend(ax)
save(fig, "final-fight-lifetime")

# 3. Pong memory by particle type.
types = [("spark", "Spark (8 B)"), ("standard", "Standard (20 B)"), ("smoke", "Smoke (48 B)"),
         ("debris", "Debris (128 B)")]
ticks = [name for _, name in types]
fig, ax = figure("Memory (MB)", ticks)
bars(ax, {(i, a): median_of(data["pong" if t == "standard" else f"pong-{t}"][a], "rss_mb")
          for i, (t, _) in enumerate(types) for a in ALLOCS}, ticks)
legend(ax)
save(fig, "final-particle-size")
print("ok")
