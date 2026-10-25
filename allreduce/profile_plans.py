#!/usr/bin/env python3
"""Report the execution plans and establish whether allReduce() prunes.

PROFILE (one warm run, after one unprofiled run) of Native, allReduce and Leveled on
  running   the transfer example A-10->B-30->C-20->D plus a branch C-50->E
  alpha     Bitcoin Alpha, k = 2 and 3 (Native times out at k = 4)
using the E2 query shapes. For every operator we save rows and db hits, and
summarise the expand operator's rows: if allReduce prunes, its expand produces
fewer rows than Native's VarLengthExpand.
Writes results/allreduce/plans_full.txt (whole trees) and plans_summary.csv.
"""
import csv, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))       # repository root
sys.path.insert(0, HERE)
import e2_realworld_neo4j as H
from run_allreduce import q_allreduce_e2
from neo4j import GraphDatabase, basic_auth

OUT = os.path.join(os.path.dirname(HERE), "results", "allreduce")
os.makedirs(OUT, exist_ok=True)

RUNNING = [(1, 2, 10), (2, 3, 30), (3, 4, 20), (3, 5, 50)]   # A=1 B=2 C=3 D=4 E=5


def walk(p, depth=0):
    yield depth, p
    for c in p.get("children", []):
        yield from walk(c, depth + 1)


def profile(s, q):
    s.run(q).consume()                                  # warm, unprofiled
    pq = ("CYPHER 25 PROFILE " + q[len("CYPHER 25 "):]) if q.startswith("CYPHER 25 ") else "PROFILE " + q
    summ = s.run(pq).consume()
    return summ.profile


def main():
    drv = GraphDatabase.driver(H.URI, auth=basic_auth(H.USER, H.PASS))
    full = open(os.path.join(OUT, "plans_full.txt"), "w")
    rows = []
    for g, edges, ks in (("running", RUNNING, [3]), ("alpha", H.load_bitcoin("alpha"), [2, 3])):
        for approach in ("native", "allreduce", "leveled"):
            with drv.session(database=H.DB) as s:
                H.reset_db(s)
                (H.build_leveled(s, edges, "<") if approach == "leveled" else H.build_native(s, edges))
                for k in ks:
                    q = {"native": H.q_native(k, "<"), "allreduce": q_allreduce_e2(k),
                         "leveled": H.q_leveled(k)}[approach]
                    prof = profile(s, q)
                    full.write(f"\n===== {g} {approach} k<={k} =====\n{q}\n")
                    total_hits, expands = 0, []
                    for d, op in walk(prof):
                        a = op.get("args", {})
                        hits = op.get("dbHits", 0); total_hits += hits
                        full.write(f"{'  '*d}{op['operatorType']:<34} rows={op.get('rows',0):<10} "
                                   f"dbHits={hits:<10} {a.get('Details','')}\n")
                        if "Expand" in op["operatorType"] or "Repeat" in op["operatorType"]:
                            expands.append(f"{op['operatorType'].split('@')[0]}={op.get('rows', 0)}")
                    res = s.run(q).single()[0]
                    rows.append([g, approach, k, " ".join(expands), total_hits, res])
                    print(g, approach, k, expands, total_hits, res, flush=True)
    with drv.session(database=H.DB) as s:
        H.reset_db(s)
    full.close()
    with open(os.path.join(OUT, "plans_summary.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["graph", "approach", "k", "expand_operators_rows", "total_db_hits", "answer"])
        w.writerows(rows)
    drv.close()


if __name__ == "__main__":
    main()
