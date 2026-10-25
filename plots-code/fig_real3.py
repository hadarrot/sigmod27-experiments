#!/usr/bin/env python3
"""Figure 5: query latency vs k on Bitcoin Alpha, Bitcoin OTC and CollegeMsg (days),
for Native and Leveled, built on the paper's own figure code (figures.py)."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.dirname(HERE)                      # repository root
sys.path.insert(0, HERE)
import figures as F
from matplotlib.lines import Line2D
import matplotlib.pyplot as plt

PANELS = [(os.path.join(EXP, "results", "e2_neo4j_alpha_raw.csv"), "Alpha"),
          (os.path.join(EXP, "results", "e2_neo4j_otc_raw.csv"), "OTC"),
          (os.path.join(EXP, "results", "e2_neo4j_collegemsg_raw.csv"), "CollegeMsg")]

def main(out):
    F._style()
    approaches = ["native", "leveled"]
    fig, axes = plt.subplots(1, 3, figsize=(732/F.DPI, 624/F.DPI), sharey=True)
    for ax, (path, title) in zip(axes, PANELS):
        F._lat_panel(ax, F.read_raw(path), approaches)
        ax.set_title(title, fontsize=F.FONT_PT, pad=4)
        ax.set_ylim(5e1, 1.5e5)
        ax.set_xticks([0, 5, 10]); ax.set_xticklabels(["2", "64", "unb."], rotation=0, fontsize=F.FONT_PT-1)
    axes[1].set_xlabel("path length $k$", fontsize=F.FONT_PT)
    axes[0].set_ylabel("query latency (ms)", fontsize=F.FONT_PT)
    handles = [Line2D([0], [0], color=c, ls=l, marker=m, ms=4, lw=1.0, label=lab)
               for c, l, m, lab in (F._LAT_STYLE[a] for a in approaches)]
    handles += [Line2D([0], [0], color="0.55", ls="-.", lw=1.0, label="timeout (60s)"),
                Line2D([0], [0], color="0.0", ls="None", marker="x", ms=5, mew=1.2, label="T.O.")]
    fig.legend(handles=handles, loc="upper center", ncol=2, fontsize=F.FONT_PT, frameon=False,
               bbox_to_anchor=(0.5, 0.995), handlelength=1.4, columnspacing=0.9, handletextpad=0.4)
    fig.subplots_adjust(left=0.21, right=0.97, top=0.70, bottom=0.28, wspace=0.18)
    fig.savefig(out, dpi=F.DPI); plt.close(fig); return out

if __name__ == "__main__":
    print(main(sys.argv[1] if len(sys.argv) > 1 else "latency_vs_k_real_3.png"))
