#!/usr/bin/env python3
"""Emit the dashboard's E3 table rows from the E3 result CSVs.

Same source as the paper's table (plots-code/gen_e3_table.py), so the paper,
the CSVs and the dashboard cannot drift apart.
"""
import csv, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KS = ["2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "unbounded"]

WIN   = 'style="background:rgba(81,207,102,0.32);color:#0b0f14"'
LOSS  = 'style="background:rgba(255,107,107,0.30);color:#0b0f14"'
INF   = 'style="background:rgba(81,207,102,0.55);color:#0b0f14"'
TO    = 'style="background:rgba(255,212,59,0.42);color:#0b0f14"'
BTO   = 'style="background:rgba(197,108,255,0.40);color:#ffffff"'
BOOM  = 'style="background:rgba(197,108,255,0.62);color:#ffffff"'
BUILD = 'style="background:transparent;color:#cdd6e0"'

GROUPS = [
    ("sf0.1", "SF0.1 — 1,357 persons / 14,073 edges (density 10.4)"),
    ("sf0.3", "SF0.3 — 3,200 persons / 44,760 edges (density 14.0)"),
    ("sf1",   "SF1 — 9,163 persons / 180,623 edges (density 19.7)"),
    ("sf3",   "SF3 — 22,842 persons / 565,247 edges (density 24.7)"),
    ("sf10",  "SF10 — 62,371 persons / 1,938,516 edges (density 31.1)"),
    ("sf30",  "SF30 — 157,444 persons / 6,017,657 edges (density 38.2)"),
]


def cell(v):
    if v == "∞":                      return f'<td {INF}><b>&infin;</b></td>'
    if v.startswith("bOOM"):          return f'<td {BOOM}>bOOM</td>'
    if v.startswith("bTO"):           return f'<td {BTO}>bT.O.</td>'
    if v.startswith("qTO") or v in ("T.O.", "TO"):
                                      return f'<td {TO}>T.O.</td>'
    f = float(v)
    return f'<td {WIN if f >= 1 else LOSS}>{f:.2f}</td>'


def build(v):
    if v == "OOM": return "build OOM"
    if v == "":    return "build T.O."
    s = float(v) / 1000
    return f"{s:,.1f} s" if s >= 100 else f"{s:.2f} s"


def main():
    rows = {}
    for sf, _ in GROUPS:
        p = os.path.join(ROOT, "results", f"e3_snb_{sf}.csv")
        for r in csv.DictReader(open(p)):
            rows[(sf, r["approach"])] = r
    out = []
    for sf, label in GROUPS:
        out.append(f'          <tr class="grouphdr"><td colspan="13"><i>{label}</i></td></tr>')
        for appr, name in (("leveled", "Leveled"), ("ean", "EAN")):
            r = rows[(sf, appr)]
            cells = "".join(cell(r[k]) for k in KS)
            out.append(f'          <tr><th class="rowh">{name}</th>'
                       f'<td {BUILD}>{build(r["build_ms"])}</td>{cells}</tr>')
    print("\n".join(out))


if __name__ == "__main__":
    main()
