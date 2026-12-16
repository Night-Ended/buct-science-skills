"""Plot individual independent units and two-sided t intervals by group."""

import csv
import math
import statistics
from pathlib import Path
from collections import defaultdict
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.stats import t


def plot(rows, group, value, order, ylabel, out, seed=17, error="ci95", xlabel=""):
    modes = {
        "sd": "±1 sample SD",
        "se": "±1 standard error of the mean",
        "ci95": "two-sided 95% t interval for the mean",
    }
    if error not in modes:
        raise ValueError("sd, se or ci95")
    out = Path(out)
    out.mkdir(exist_ok=True)
    by = defaultdict(list)
    for r in rows:
        x = float(r[value])
        if not math.isfinite(x) or r[group] in ("", None):
            raise ValueError("filter and record exclusions before plotting")
        by[r[group]].append(x)
    assert set(by) == set(order) and len(order) == len(by) and order
    rng = np.random.default_rng(seed)
    width = max(6, 1.2 * len(order))
    fig, ax = plt.subplots(figsize=(width, 4.6), layout="constrained")
    table = []
    points = []
    for i, g in enumerate(order):
        vals = by[g]
        n = len(vals)
        mean = statistics.mean(vals)
        h = (
            statistics.stdev(vals)
            * (
                {
                    "sd": 1,
                    "se": 1 / math.sqrt(n),
                    "ci95": t.ppf(0.975, n - 1) / math.sqrt(n),
                }[error]
            )
            if n > 1
            else None
        )
        xx = i + rng.uniform(-0.2, 0.2, n)
        artist = ax.scatter(
            xx, vals, s=11, alpha=0.45, color="#187E87", edgecolors="none"
        )
        np.testing.assert_allclose(artist.get_offsets()[:, 1], vals)
        points.extend(zip([g] * n, xx, vals))
        low, high = (mean - h, mean + h) if n > 1 else (None, None)
        marker, _, bars = ax.errorbar(
            i, mean, yerr=h, fmt="D", ms=6, color="#993718", capsize=5, lw=2, zorder=5
        )
        np.testing.assert_allclose(marker.get_ydata().astype(float), [np.mean(vals)])
        if n > 1:
            check = np.std(vals, ddof=1)
            if error != "sd":
                check /= np.sqrt(n)
            if error == "ci95":
                check *= t.ppf(0.975, n - 1)
            np.testing.assert_allclose(
                bars[0].get_segments()[0][:, 1],
                [np.mean(vals) - check, np.mean(vals) + check],
            )
        table.append((g, n, mean, low, high))
    ax.set_xticks(range(len(order)), [f"{g}\nn={len(by[g])}" for g in order])
    ax.set_ylabel(ylabel)
    ax.set_xlabel(xlabel)
    ax.set_title(modes[error], loc="left", fontsize=10)
    ax.spines[["top", "right"]].set_visible(False)
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#e6e6e6")
    fig.canvas.draw()
    labels = [obj.get_window_extent() for obj in ax.get_xticklabels()]
    if any(a.overlaps(b) for a, b in zip(labels, labels[1:])):
        raise ValueError("overlapping labels; wrap or widen")
    for name, head, data in [
        ("summary", ["group", "n", "mean", "low_" + error, "high_" + error], table),
        ("points", ["group", "plot_x", "value"], points),
    ]:
        with (out / (name + ".csv")).open("w", newline="") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(data)
    note = f"{ylabel} by {xlabel or group} (equally spaced categories). Each dot is one independent unit. Diamonds show group means. Bars show {modes[error]} for n >= 2. n is shown under each category. Jitter on x only (seed {seed})."
    (out / "caption.txt").write_text(note, encoding="utf-8")
    with plt.rc_context({"pdf.fonttype": 42, "svg.fonttype": "none"}):
        for ext in ["png", "pdf", "svg"]:
            fig.savefig(out / ("figure." + ext), dpi=300)
    plt.close(fig)
    return table
