#!/usr/bin/env python3
"""Result figures for the SIGMOD'27 paper.

RECONSTRUCTED. The original `plots-code/figures.py` lived outside any repo and
was lost with the directory that held it. Only one function body survived in a
Claude Code transcript, together with the function index and the data-source
paths. Everything else here was rebuilt from those fragments plus the committed
PNGs themselves, which fix the palette (Okabe-Ito), the dpi (220), the figure
sizes and the legend layout.

`fig_latency_vs_k_real` is the control: it regenerates a figure we still have,
from data we still have, so `python3 figures.py --check` can compare it against
the committed PNG. It currently reproduces 91.5% of pixels exactly, with the
same fonts, palette, markers, scales and figure size. The residual is layout
drift of a pixel or two, since the original margin constants were not recovered
and were refitted numerically.

This file is committed. The original was not, which is why it was lost.
"""
import argparse
import csv
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(ROOT, "results")

FONT_PT = 9
TIMEOUT_MS = 60_000          # the 60 s query cap, drawn as a rule
DPI = 220

# Okabe-Ito, read off the committed PNGs: black for Native, #E69F00 for Leveled.
# (color, linestyle, marker, label)
_LAT_STYLE = {
    "native":  ("#000000", "-",  "o", "Native"),
    "leveled": ("#E69F00", ":",  "^", "Leveled"),
    "ean":     ("#0072B2", "--", "s", "EAN"),
}

# K_VALUES of the harness, as x positions 0..10.
K_VALUES = [2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, "unbounded"]
XT = [0, 4, 8, 10]
XL = ["2", "32", "512", "unb."]


def _style():
    plt.rcParams.update({
        "font.family": "serif",
        "font.serif": ["cmr10"],
        "mathtext.fontset": "cm",
        "axes.formatter.use_mathtext": True,
        "axes.unicode_minus": False,
        "font.size": FONT_PT,
        "axes.linewidth": 0.8,
    })


def read_raw(path):
    """raw CSV -> {approach: {k: latency_ms or None}} keyed by the harness's k."""
    out = {}
    with open(path) as f:
        for r in csv.DictReader(f):
            v = r["query_trimmed_mean_ms"]
            out.setdefault(r["approach"], {})[r["k"]] = float(v) if v else None
    return out


def _lat_series(series):
    """Latency per x position, with None where the approach failed."""
    return [series.get(str(k)) for k in K_VALUES]


def _lat_panel(ax, data, approaches):
    """One panel: latency against path length, log y, with the timeout rule and
    an x marker on the rule at the first k an approach failed at."""
    ax.axhline(TIMEOUT_MS, color="0.55", ls="-.", lw=1.0, zorder=1)
    for app in approaches:
        if app not in data:
            continue
        colour, ls, marker, _ = _LAT_STYLE[app]
        ys = _lat_series(data[app])
        xs_ok = [i for i, y in enumerate(ys) if y is not None]
        if not xs_ok:
            continue
        ax.plot(xs_ok, [ys[i] for i in xs_ok], color=colour, ls=ls, marker=marker,
                ms=4, lw=1.0, zorder=3)
        # first failure: join the last good point to an x on the timeout rule,
        # so a vanishing line is never mistaken for a missing measurement.
        last = xs_ok[-1]
        if last + 1 < len(ys) and ys[last + 1] is None:
            ax.plot([last, last + 1], [ys[last], TIMEOUT_MS], color=colour, ls=ls,
                    lw=1.0, zorder=3)
            ax.plot([last + 1], [TIMEOUT_MS], color="0.0", ls="None", marker="x",
                    ms=5, mew=1.2, zorder=4)
    ax.set_yscale("log")
    ax.set_xticks(XT)
    ax.set_xticklabels(XL, rotation=45, fontsize=FONT_PT)
    ax.tick_params(labelsize=FONT_PT)
    ax.grid(True, which="major", axis="y", ls=":", lw=0.5, color="0.85", zorder=0)
    ax.set_axisbelow(True)


def _legend(fig, approaches, ncol):
    handles = [Line2D([0], [0], color=c, ls=l, marker=m, ms=4, lw=1.0, label=lab)
               for c, l, m, lab in (_LAT_STYLE[a] for a in approaches)]
    handles += [Line2D([0], [0], color="0.55", ls="-.", lw=1.0, label="timeout (60s)"),
                Line2D([0], [0], color="0.0", ls="None", marker="x", ms=5, mew=1.2,
                       label="Native T.O.")]
    fig.legend(handles=handles, loc="upper center", ncol=ncol, fontsize=FONT_PT,
               frameon=False, bbox_to_anchor=(0.5, 0.995), handlelength=1.4,
               columnspacing=0.9, handletextpad=0.4)


def fig_latency_vs_k_real(out="latency_vs_k_real.png"):
    """E2, Bitcoin Alpha and OTC. The control figure: we still have the original."""
    _style()
    panels = [("alpha", "Bitcoin Alpha"), ("otc", "Bitcoin OTC")]
    approaches = ["native", "leveled"]
    fig, axes = plt.subplots(1, 2, figsize=(732/DPI, 624/DPI), sharey=True)
    for ax, (ds, title) in zip(axes, panels):
        data = read_raw(os.path.join(RESULTS, f"e2_neo4j_{ds}_raw.csv"))
        _lat_panel(ax, data, approaches)
        ax.set_title(title, fontsize=FONT_PT, pad=4)
        ax.set_ylim(1e2, 1.5e5)
        ax.set_xlabel("path length $k$", fontsize=FONT_PT)
    axes[0].set_ylabel("query latency (ms)", fontsize=FONT_PT)
    _legend(fig, approaches, ncol=2)
    fig.subplots_adjust(left=0.21, right=0.97, top=0.70, bottom=0.28, wspace=0.10)
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def fig_latency_vs_k_snb(out="latency_vs_k_snb.png", scale_factors=("0.1", "0.3", "1", "3", "10")):
    """E3, LDBC SNB. One panel per scale factor, same conventions as E2's figure."""
    _style()
    approaches = ["native", "ean", "leveled"]
    n = len(scale_factors)
    # a single row keeps the float short, which matters against the page limit
    ncols = n if n <= 5 else 3
    nrows = (n + ncols - 1) // ncols
    fig, axes = plt.subplots(nrows, ncols, figsize=(7.0, 1.70 * nrows + 0.85),
                             sharey=True, squeeze=False)
    flat = [a for row in axes for a in row]
    for ax, sf in zip(flat, scale_factors):
        path = os.path.join(RESULTS, f"e3_snb_sf{sf}_raw.csv")
        if not os.path.exists(path):
            ax.set_visible(False)
            continue
        data = read_raw(path)
        _lat_panel(ax, data, approaches)
        ax.set_title(f"SF{sf}", fontsize=FONT_PT, pad=4)
        ax.set_ylim(1e2, 1.5e5)
        ax.set_xlabel("path length $k$", fontsize=FONT_PT)
    for ax in flat[len(scale_factors):]:
        ax.set_visible(False)
    for row in axes:
        row[0].set_ylabel("query latency (ms)", fontsize=FONT_PT)
    _legend(fig, approaches, ncol=5)
    fig.subplots_adjust(left=0.065, right=0.99, top=0.80, bottom=0.26, wspace=0.18, hspace=0.60)
    fig.savefig(out, dpi=DPI)
    plt.close(fig)
    return out


def check(reference, outdir):
    """Regenerate E2's figure and compare it against the committed PNG."""
    import numpy as np
    from PIL import Image
    got = fig_latency_vs_k_real(os.path.join(outdir, "latency_vs_k_real.png"))
    a, b = Image.open(got).convert("RGB"), Image.open(reference).convert("RGB")
    print(f"reconstructed {a.size}   committed {b.size}")
    if a.size != b.size:
        print("sizes differ - not comparable pixelwise yet")
        return
    d = np.abs(np.asarray(a, int) - np.asarray(b, int))
    print(f"identical pixels: {100*(d.max(axis=2)==0).mean():.2f}%   mean abs diff: {d.mean():.2f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--check", metavar="REFERENCE_PNG")
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    if a.check:
        check(a.check, a.out_dir)
    else:
        print(fig_latency_vs_k_real(os.path.join(a.out_dir, "latency_vs_k_real.png")))
