#!/usr/bin/env python3
"""Generate the big results-template CSV (placeholders to fill after running).

Dimensions: engine x query_type x density x graph_size(N) x path_length(k) x approach.
Wide layout: one row per (engine, query_type, density, N, approach); k values are columns.
Each k cell = speedup vs native (to fill). build_ms is a separate column (build is once per
approach, reused across k). A 'status' note column is included for TIMEOUT/OOM/OK.
"""
import csv, os

ENGINES     = ["neo4j", "kuzu"]
QUERY_TYPES = ["Q_mono"]   # only Q_mono for now
DENSITIES   = [1, 5, 10]
NODES       = [100, 1000, 10000, 100000, 1000000]
APPROACHES  = ["native", "EAN", "leveled"]
K_VALUES    = ["2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "unbounded"]

PLACEHOLDER = ""   # fill after running

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results_template.csv")
with open(out, "w", newline="") as f:
    w = csv.writer(f)
    header = ["engine", "query_type", "density", "nodes_N", "approach",
              "build_ms"] + [f"k={k}" for k in K_VALUES] + ["status_notes"]
    w.writerow(header)
    for eng in ENGINES:
        for qt in QUERY_TYPES:
            for d in DENSITIES:
                for n in NODES:
                    for ap in APPROACHES:
                        row = [eng, qt, d, n, ap, PLACEHOLDER] + \
                              [PLACEHOLDER] * len(K_VALUES) + [PLACEHOLDER]
                        w.writerow(row)
n_rows = len(ENGINES)*len(QUERY_TYPES)*len(DENSITIES)*len(NODES)*len(APPROACHES)
print(f"wrote {out}  ({n_rows} data rows, k as columns)")
print("cell = speedup vs native (to fill); build_ms separate; status_notes for TIMEOUT/OOM")
