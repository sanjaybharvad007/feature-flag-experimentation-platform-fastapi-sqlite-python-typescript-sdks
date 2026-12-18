"""Turn results/*.json into the figures and the summary table used in the README."""
import json
import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS, FIGURES = ROOT / "results", ROOT / "results" / "figures"
BLUE, ORANGE, AQUA, INK, MUTED, GRID, REF = "#257de0", "#f47230", "#00b894", "#191919", "#666666", "#e6e6e6", "#9a9a9a"

plt.rcParams.update({"font.size": 10, "axes.edgecolor": MUTED, "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "axes.axisbelow": True, "figure.dpi": 130, "savefig.bbox": "tight"})


def load(name):
    return json.loads((RESULTS / f"{name}.json").read_text())


def finish(fig, name):
    FIGURES.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIGURES / f"{name}.png")
    plt.close(fig)
    print("wrote", f"results/figures/{name}.png")


def bucketing():
    f = load("bucketing")["functions"]
    order = [("fnv1a_only", "FNV-1a\nalone"), ("fnv1a_fmix (used)", "FNV-1a +\nfinaliser (used)"), ("murmur3_32", "MurmurHash3"), ("sha256_first_4_bytes", "SHA-256")]
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8))
    for ax, key, title, ref in ((axes[0], "sd", "Spread of the z-scores (dashed: ideal)", 1.0), (axes[1], "share_beyond_3", "Flags over 3 standard errors off, % (dashed: chance)", 0.27)):
        values = [f[k]["split_inside_rollout"][key] * (100 if key != "sd" else 1) for k, _ in order]
        ax.bar([n for _, n in order], values, color=[REF, BLUE, REF, REF], width=0.6)
        ax.grid(axis="x", visible=False)
        ax.axhline(ref, color=INK, lw=1, ls="--")
        for i, v in enumerate(values):
            ax.text(i, v, f"{v:.2f}" if key == "sd" else f"{v:.1f}", ha="center", va="bottom", color=INK)
        ax.set_title(title, loc="left")
        ax.set_ylim(0, max(values) * 1.15)
    finish(fig, "bucketing")
