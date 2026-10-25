#!/usr/bin/env python3
"""allReduce figure: query latency vs k for Native, allReduce and Leveled on three
graphs, in the style of the paper's latency figures (plots-code/figures.py)."""
import csv, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.dirname(HERE)                      # repository root
sys.path.insert(0, HERE)
import figures as F
from matplotlib.lines import Line2D
import matplotlib.pyplot as plt
F._LAT_STYLE["allreduce"] = ("#009E73", "-.", "D", "allReduce")   # Okabe-Ito green

def load(path, **key):
    out = {}
    for r in csv.DictReader(open(path)):
        if all(r.get(c) == v for c, v in key.items()):
            v = r["query_trimmed_mean_ms"]
            out.setdefault(r["approach"], {})[r["k"]] = float(v) if v else None
    return out

def panel(paper, ar, **key):
    d = load(paper, **key); d.update(load(ar, **key)); return d

PANELS = [
  (panel(f"{EXP}/results/e1_neo4j_density1_raw.csv", f"{EXP}/results/allreduce/e1_allreduce_density1.csv", density="1.0", nodes="10000"), "$D{=}1$"),
  (panel(f"{EXP}/results/e1_neo4j_density10_raw.csv", f"{EXP}/results/allreduce/e1_allreduce_density10.csv", density="10.0", nodes="1000"), "$D{=}10$"),
  (panel(f"{EXP}/results/e2_neo4j_alpha_raw.csv", f"{EXP}/results/allreduce/e2_allreduce.csv", dataset="alpha"), "Alpha"),
]

def main(out):
    F._style()
    apps = ["native", "allreduce", "leveled"]
    fig, axes = plt.subplots(1, 3, figsize=(732/F.DPI, 624/F.DPI), sharey=True)
    for ax, (data, title) in zip(axes, PANELS):
        F._lat_panel(ax, data, apps)
        ax.set_title(title, fontsize=F.FONT_PT, pad=4)
        ax.set_ylim(5, 1.5e5)
        ax.set_xticks([0, 5, 10]); ax.set_xticklabels(["2", "64", "unb."], rotation=0, fontsize=F.FONT_PT-1)
    axes[1].set_xlabel("path length $k$", fontsize=F.FONT_PT)
    axes[0].set_ylabel("query latency (ms)", fontsize=F.FONT_PT)
    h = [Line2D([0], [0], color=c, ls=l, marker=m, ms=4, lw=1.0, label=lab) for c, l, m, lab in (F._LAT_STYLE[a] for a in apps)]
    h += [Line2D([0], [0], color="0.55", ls="-.", lw=1.0, label="timeout (60s)"),
          Line2D([0], [0], color="0.0", ls="None", marker="x", ms=5, mew=1.2, label="T.O.")]
    fig.legend(handles=h, loc="upper center", ncol=3, fontsize=F.FONT_PT, frameon=False, bbox_to_anchor=(0.5, 0.995),
               handlelength=1.4, columnspacing=0.9, handletextpad=0.4)
    fig.subplots_adjust(left=0.21, right=0.97, top=0.70, bottom=0.28, wspace=0.18)
    fig.savefig(out, dpi=F.DPI); plt.close(fig)
    for data, title in PANELS:
        print(title, {a: [None if v is None else round(v) for v in F._lat_series(data.get(a, {}))] for a in apps})
    return out

if __name__ == "__main__":
    print(main(sys.argv[1] if len(sys.argv) > 1 else "allreduce_latency.png"))
