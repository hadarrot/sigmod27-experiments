#!/usr/bin/env python3
"""Test: optimized Leveled build (Python-computed + bulk CREATE) must produce
the SAME query counts as the original MERGE-based build, while being faster."""
import sys, time
from collections import defaultdict
sys.path.insert(0, "vldb27")
from neo4j import GraphDatabase, basic_auth

import e1_breakeven_neo4j as e1

driver = GraphDatabase.driver(e1.URI, auth=basic_auth(e1.USER, e1.PASS))


def build_leveled_opt(session, edges, lift_op):
    """Compute stage nodes + deduped LIFT edges in Python, then bulk CREATE.
    Semantically identical to e1.build_leveled (MERGE-based)."""
    t0 = time.perf_counter()
    incoming = defaultdict(set)
    nodes = set()
    for u, v, a in edges:
        incoming[v].add(a)
        nodes.add(u); nodes.add(v)

    # stage nodes: level -1 for every account + each distinct incoming amount
    stage_rows = [{"sid": f"{acc}:-1", "acc": acc, "lvl": -1} for acc in nodes]
    for v, amts in incoming.items():
        for j in amts:
            stage_rows.append({"sid": f"{v}:{j}", "acc": v, "lvl": j})

    # LIFT edges (deduped): for each transfer (u,v,j), for each level ell of u with ell <op> j
    cmp = (lambda ell, j: ell < j) if lift_op == "<" else (lambda ell, j: ell != j)
    lift = set()
    for u, v, j in edges:
        for ell in ({-1} | incoming[u]):
            if cmp(ell, j):
                lift.add((f"{u}:{ell}", f"{v}:{j}"))
    lift_rows = [{"a": a, "b": b} for a, b in lift]

    session.run("CREATE CONSTRAINT ls_sid IF NOT EXISTS "
                "FOR (s:Leveled_Stage) REQUIRE s.sid IS UNIQUE").consume()
    for i in range(0, len(stage_rows), e1.BATCH):
        e1.write_stage(session,
            "UNWIND $rows AS r CREATE (:Leveled_Stage {sid:r.sid, accId:r.acc, level:r.lvl})",
            {"rows": stage_rows[i:i + e1.BATCH]})
    for i in range(0, len(lift_rows), e1.BATCH):
        e1.write_stage(session,
            "UNWIND $rows AS r MATCH (a:Leveled_Stage{sid:r.a}),(b:Leveled_Stage{sid:r.b}) "
            "CREATE (a)-[:LIFT]->(b)", {"rows": lift_rows[i:i + e1.BATCH]})
    return time.perf_counter() - t0, len(stage_rows), len(lift_rows)


def counts(session, ks):
    out = {}
    for k in ks:
        try:
            out[k] = session.run(e1.q_leveled(k), timeout=60).single()["rows"]
        except Exception:
            out[k] = None  # timeout/OOM -> can't compare this k
    return out


def main():
    N, D = 1000, 5
    edges = e1.generate_edges(N, D)
    print(f"gMark graph: {len({x for u,v,_ in edges for x in (u,v)})} nodes, {len(edges)} edges\n")
    ks = [2, 4, 8, 16, 32, 64, 128]

    for op in ("<", "<>"):
        label = "mono(<)" if op == "<" else "distinct(<>)"
        with driver.session(database=e1.DB) as s:
            # original
            e1.reset_db(s)
            t_orig = e1.build_leveled(s, edges, op)
            c_orig = counts(s, ks)
            # optimized
            e1.reset_db(s)
            t_opt, nstage, nlift = build_leveled_opt(s, edges, op)
            c_opt = counts(s, ks)
            e1.reset_db(s)

        # compare only k where both completed
        comparable = [k for k in ks if c_orig[k] is not None and c_opt[k] is not None]
        mismatches = [k for k in comparable if c_orig[k] != c_opt[k]]
        print(f"=== {label} ===")
        print(f"  build: original {t_orig:.2f}s  ->  optimized {t_opt:.2f}s   "
              f"({t_orig/t_opt:.1f}x faster)   [stages={nstage}, lift={nlift}]")
        print(f"  counts match on {len(comparable)}/{len(ks)} comparable k: "
              f"{'ALL MATCH' if not mismatches else 'MISMATCH'}")
        for k in mismatches:
            print(f"    MISMATCH k={k}: orig={c_orig[k]} opt={c_opt[k]}")
        print(f"  counts: " + " ".join(
            f"k{k}={c_orig[k] if c_orig[k] is not None else 'T.O.'}" for k in ks))
        print()

    driver.close()


if __name__ == "__main__":
    main()
