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


def peeking():
    s = load("statistics")
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8))
    p = s["peeking"]
    axes[0].plot([r["looks"] for r in p], [100 * r["false_positive_rate"] for r in p], "o-", color=ORANGE, lw=2)
    axes[0].axhline(5, color=INK, lw=1, ls="--")
    axes[0].text(20, 5.6, "the 5% the test promises", ha="right", color=MUTED, fontsize=8)
    for r in p:
        axes[0].text(r["looks"], 100 * r["false_positive_rate"] + 1, f"{100 * r['false_positive_rate']:.0f}%", ha="center", color=INK)
    axes[0].set_xticks([r["looks"] for r in p]); axes[0].set_ylim(0, 30)
    axes[0].set_xlabel("Times the results were checked, stopping at the first significant one"); axes[0].set_ylabel("False positives in A/A tests (%)")
    axes[0].set_title("Peeking", loc="left")
    for units, color in ((10_000, REF), (100_000, BLUE)):
        part = [r for r in s["srm"] if r["units"] == units]
        axes[1].plot([100 * r["true_treatment_share"] for r in part], [100 * r["detected"] for r in part], "o-", color=color, lw=2, label=f"{units:,} units")
    axes[1].set_xlabel("True share of traffic in treatment (%), configured 50"); axes[1].set_ylabel("Mismatch detected (%)")
    axes[1].set_title("Sample ratio mismatch check", loc="left"); axes[1].legend(frameon=False)
    finish(fig, "statistics")


def kill_switch():
    k = load("performance")["kill_switch"]
    fig, ax = plt.subplots(figsize=(5.4, 3.8))
    x = [r["poll_seconds"] for r in k]
    ax.plot(x, [r["mean_seconds"] for r in k], "o-", color=BLUE, lw=2, label="Mean")
    ax.plot(x, [r["max_seconds"] for r in k], "o-", color=REF, lw=2, label="Slowest")
    ax.plot([0, 2], [0, 2], color=INK, lw=1, ls="--", label="One polling interval")
    ax.set_xlabel("SDK polling interval (s)"); ax.set_ylabel("Seconds until the SDK serves the off variant")
    ax.set_title("Kill switch propagation", loc="left"); ax.legend(frameon=False)
    finish(fig, "kill_switch")


def summary():
    c, s, p, e, b = load("cross_language")["runs"], load("statistics"), load("performance"), load("experiment"), load("bucketing")
    lines = ["| Measurement | Value |", "|---|---|",
             f"| Python and TypeScript disagreements | {sum(r['mismatches'] for r in c)} of {sum(r['cases'] for r in c):,} evaluations |",
             f"| Local evaluation: Python / TypeScript | {sum(r['python_microseconds_per_evaluation'] for r in c) / len(c):.1f} / {sum(r['typescript_microseconds_per_evaluation'] for r in c) / len(c):.1f} microseconds |",
             f"| A/A false positive rate | {100 * s['aa_false_positive_rate']['rate']:.1f}% |",
             f"| Power at the planned sample size | {100 * s['power']['achieved']:.1f}% (designed 80%) |",
             f"| 95% interval coverage | {100 * s['interval_coverage']['achieved']:.1f}% |"]
    lines += [f"| False positives with {r['looks']} looks | {100 * r['false_positive_rate']:.1f}% |" for r in s["peeking"]]
    lines += [f"| Rollout asked {r['asked_percent']}% | achieved {r['achieved_percent']:.3f}% |" for r in b["rollout_accuracy"]]
    lines += [f"| Kill switch, polling every {r['poll_seconds']} s | mean {r['mean_seconds']:.2f} s, slowest {r['max_seconds']:.2f} s |" for r in p["kill_switch"]]
    lines.append(f"| Ruleset poll, 200 flags: full / not modified | {p['ruleset']['full_ms_p50']:.1f} ms, {p['ruleset']['bytes_full']:,} bytes / {p['ruleset']['not_modified_ms_p50']:.1f} ms, 0 bytes |")
    lines.append(f"| Planted 10% -> 12%: estimate | {100 * e['conversion']['rate_a']:.1f}% -> {100 * e['conversion']['rate_b']:.1f}%, interval {100 * e['conversion']['ci_low']:.1f} to {100 * e['conversion']['ci_high']:.1f} points |")
    (RESULTS / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    for step in (bucketing, peeking, kill_switch, summary):
        step()
