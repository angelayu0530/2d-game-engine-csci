"""Frame time spread for the paper: one panel per game, no title (the LaTeX caption explains it).

Usage: python3 scripts/paper_boxplot.py [out-dir]   (default: results/charts/paper)
Writes frame-time-spread.pdf (vector, for LaTeX) and frame-time-spread.png.
"""
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import load_count
from plot import COLORS, FRAME_BUDGET_MS, plt
from matplotlib.colors import to_rgba

ROOT = Path(__file__).resolve().parent.parent
TRACES = ROOT / "results" / "traces" / "5M"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results" / "charts" / "paper"
OUT.mkdir(parents=True, exist_ok=True)
GAMES = [("pong", "(a) Pong"), ("pokemon", "(b) Pokémon"), ("fight", "(c) Boss fight")]
ALLOCS = ["heap", "pool", "arena"]

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
    "mathtext.fontset": "stix",
    "font.size": 10,
    "axes.spines.top": True,
    "axes.spines.right": True,
    "axes.linewidth": 0.8,
    "xtick.direction": "in",
    "ytick.direction": "in",
    "xtick.top": False,
    "ytick.right": True,
    "xtick.major.width": 0.8,
    "ytick.major.width": 0.8,
    "ytick.minor.visible": True,
    "xtick.minor.visible": False,
})

data = load_count(TRACES)
fig, axes = plt.subplots(1, 3, figsize=(7.0, 3.0), layout="constrained")
for ax, (game, label) in zip(axes, GAMES):
    highest = FRAME_BUDGET_MS
    for pos, a in enumerate(ALLOCS):
        runs = data[game][a]
        pooled = [ms for run in runs for ms in run["frames_ms"]]
        box = ax.boxplot([pooled], positions=[pos], widths=0.5, whis=(1, 99), showfliers=False,
                         patch_artist=True, medianprops={"color": "black", "linewidth": 1.2})
        box["boxes"][0].set(facecolor=to_rgba(COLORS[a], 0.55), edgecolor="black", linewidth=0.8)
        for part in box["whiskers"] + box["caps"]:
            part.set(color="black", linewidth=0.8)
        worst = statistics.median(max(run["frames_ms"]) for run in runs)
        ax.plot(pos, worst, marker="x", color="black", markersize=4.5, markeredgewidth=0.9, linestyle="none")
        highest = max(highest, worst)
    ax.axhline(FRAME_BUDGET_MS, color="black", linestyle="--", linewidth=0.6, dashes=(4, 3))
    ax.set_xticks(range(len(ALLOCS)), [a.capitalize() for a in ALLOCS])
    ax.tick_params(axis="x", length=0)
    ax.set_xlim(-0.6, len(ALLOCS) - 0.4)
    ax.set_ylim(0, highest * 1.1)
    ax.set_xlabel(label, fontsize=10)
axes[0].set_ylabel("Frame time (ms)")
fig.suptitle("Frame-Time Distribution by Allocator at 5M Particles", fontsize=11, fontweight="bold")
fig.text(0.5, 0.0, "All frames pooled from 5 runs per allocator (600 frames each). Box: interquartile range; "
         "line: median;\nwhiskers: 1st\u201399th percentile; \u00d7: worst frame (median across runs); "
         "dashed line: 16.7 ms (60 FPS).", ha="center", va="top", fontsize=8.5)

for ext in ("pdf", "png"):
    fig.savefig(OUT / f"frame-time-spread.{ext}", dpi=300, bbox_inches="tight", pad_inches=0.02)
print("ok")
