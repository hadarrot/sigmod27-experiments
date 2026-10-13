#!/usr/bin/env python3
"""Emit the LaTeX body of tab:e3 straight from the E3 result CSVs.

The table is generated rather than transcribed so the paper, the CSVs and
the dashboard cannot drift apart. Shading follows the paper's rule: a cell
is shaded when the transform wins, i.e. speedup >= 1 or infinite.
"""
import csv, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KS = ["2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "unbounded"]
SHADE = r"\cellcolor{gray!12}"
TO = r"{\color{black!45}\itshape T.O.}"
BTO = r"{\color{black!45}\itshape bT.O.}"
BOOM = r"{\color{black!45}\itshape bOOM}"
INF = r"$\boldsymbol{\infty}$"

GROUPS = [
    ("sf0.1",  r"SF0.1 ($\SnbSFaNodes$ persons, $\SnbSFaEdges$ edges, density $10.4$)"),
    ("sf0.3",  r"SF0.3 ($\SnbSFbNodes$ persons, $\SnbSFbEdges$ edges, density $14.0$)"),
    ("sf1",    r"SF1 ($\SnbSFcNodes$ persons, $\SnbSFcEdges$ edges, density $19.7$)"),
    ("sf3",    r"SF3 ($\SnbSFdNodes$ persons, $\SnbSFdEdges$ edges, density $24.7$)"),
    ("sf10",   r"SF10 ($\SnbSFeNodes$ persons, $\SnbSFeEdges$ edges, density $31.1$)"),
    ("sf30",   r"SF30 (157{,}444 persons, 6{,}017{,}657 edges, density $38.2$)"),
]


def load():
    rows = {}
    for sf, _ in GROUPS:
        p = os.path.join(ROOT, "results", f"e3_snb_{sf}.csv")
        if not os.path.exists(p):
            sys.exit(f"missing {p}")
        for r in csv.DictReader(open(p)):
            rows[(sf, r["approach"])] = r
    return rows


def cell(v):
    """One speedup cell -> LaTeX, shaded when the transform wins."""
    if v == "∞":
        return SHADE + INF
    if v.startswith("bOOM"):
        return BOOM
    if v.startswith("bTO"):
        return BTO
    if v.startswith("qTO") or v in ("T.O.", "TO"):
        return TO
    f = float(v)
    return (SHADE if f >= 1 else "") + f"{f:.2f}"


def build(v):
    if v == "OOM":
        return "OOM"
    if v == "":                 # build exceeded the budget, so nothing was timed
        return "T.O."
    if v.startswith("bTO") or v == "T.O.":
        return "T.O."
    return f"{float(v)/1000:.2f}"


def main():
    rows = load()
    out = []
    for i, (sf, label) in enumerate(GROUPS):
        out.append(rf"    \multicolumn{{13}}{{@{{}}l}}{{\textit{{{label}}}}}\\")
        for appr, name in (("leveled", "Leveled"), ("ean", "EAN")):
            r = rows[(sf, appr)]
            cells = " & ".join(cell(r[k]) for k in KS)
            out.append(f"    {name} & {build(r['build_ms'])} & {cells} \\\\")
        out.append(r"    \midrule")
    out.append(r"    \multicolumn{13}{@{}l}{\textit{SF100 and SF300 (up to 1{,}085{,}542 persons, 59{,}459{,}074 edges, density $54.8$)}}\\")
    print("\n".join(out))


if __name__ == "__main__":
    main()
