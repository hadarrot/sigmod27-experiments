#!/usr/bin/env python3
"""Profile allReduce (and Native, Leveled) on every graph: OTC, CollegeMsg (E2 shape,
k=2,3) and one E1 graph per density (N=1e4, exact-length shape, k=2,3).
Same profiling as allreduce/profile_plans.py. Native is profiled at k=2 only (its plan
is not needed, and its k=3 run on CollegeMsg takes over an hour). Writes
results/allreduce/plans_all_full.txt and plans_all_summary.csv."""
import csv, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.dirname(HERE)                      # repository root
OUT = os.path.join(EXP, "results", "allreduce")
sys.path.insert(0, EXP); sys.path.insert(0, HERE)
import e2_realworld_neo4j as H2
import e1_breakeven_neo4j as H1
from run_allreduce import q_allreduce_e2, q_allreduce_e1
from profile_plans import walk, profile
from neo4j import GraphDatabase, basic_auth

def run(drv, label, H, edges, ks, qs, full, rows):
    for approach in ("native", "allreduce", "leveled"):
        with drv.session(database=H.DB) as s:
            H.reset_db(s)
            (H.build_leveled(s, edges, "<") if approach == "leveled" else H.build_native(s, edges))
            for k in ks:
                if approach == "native" and k > 2:
                    continue
                q = qs[approach](k)
                prof = profile(s, q)
                full.write(f"\n===== {label} {approach} k={k} =====\n{q}\n")
                hits, ops = 0, []
                for d, op in walk(prof):
                    hits += op.get("dbHits", 0)
                    full.write(f"{'  '*d}{op['operatorType']:<34} rows={op.get('rows',0):<10} dbHits={op.get('dbHits',0):<10} {op.get('args',{}).get('Details','')}\n")
                    t = op["operatorType"].split("@")[0]
                    if "Expand" in t or "Repeat" in t or "Filter" in t and "allReduce" in str(op.get('args',{}).get('Details','')):
                        ops.append(f"{t}={op.get('rows',0)}")
                    if "Repeat" in t: ops.append("pred_in_repeat=" + str(any("span.previous" in str(c.get('args',{}).get('Details','')) for _, c in walk(op))))
                res = s.run(q).single()[0]
                rows.append([label, approach, k, " ".join(ops), hits, res]); print(rows[-1], flush=True)

def main():
    drv = GraphDatabase.driver(H2.URI, auth=basic_auth(H2.USER, H2.PASS))
    full = open(os.path.join(OUT, "plans_all_full.txt"), "w"); rows = []
    e2q = {"native": lambda k: H2.q_native(k, "<"), "allreduce": q_allreduce_e2, "leveled": H2.q_leveled}
    for ds in ("otc", "collegemsg"):
        run(drv, ds, H2, H2.load_bitcoin(ds), [2, 3], e2q, full, rows)
    e1q = {"native": lambda k: H1.q_native(k, "<"), "allreduce": q_allreduce_e1, "leveled": H1.q_leveled}
    for D in (1.0, 5.0, 10.0):
        run(drv, f"E1 N=1e4 D={D:g}", H1, H1.generate_edges(10000, D), [2, 3], e1q, full, rows)
    with drv.session(database=H2.DB) as s: H2.reset_db(s)
    full.close()
    with open(os.path.join(OUT, "plans_all_summary.csv"), "w", newline="") as f:
        w = csv.writer(f); w.writerow(["graph", "approach", "k", "operators", "total_db_hits", "answer"]); w.writerows(rows)

if __name__ == "__main__":
    main()
