#!/usr/bin/env python3
"""Cypher 25 allReduce() as a further baseline next to Native, full suite.

No measurement code of its own. For each graph it builds the Native graph with
the harness's own hard_build, then times the allReduce query with the harness's
own sweep_k / time_query (10 cold runs, trimmed mean, 60 s hard cap, early stop
after two consecutive bounded timeouts, unbounded always measured).

Same answers and path-length semantics as the paper's Native query:
  e1 (synthetic):  count of strictly increasing paths of length exactly k
  e2 / e4 (real):  distinct (s,t) pairs joined by an increasing path of length 1..k
"unbounded" is the open repetition `+` (= {1,}), as Native uses `*`.

Suites (AR_SUITE):
  e1           all 15 (N, D) configs of the paper's grid
  e2           Bitcoin Alpha, Bitcoin OTC and CollegeMsg (days)

Every count is checked against the counts already recorded for the same graph and
k in results/ (Native/EAN/Leveled, which were validated against a DP oracle).
"""
import argparse, csv, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.dirname(HERE)                      # repository root
sys.path.insert(0, EXP)

SUITE = os.environ.get("AR_SUITE", "e1")
if SUITE == "e1":
    import e1_breakeven_neo4j as H
else:
    import e2_realworld_neo4j as H
from neo4j import GraphDatabase, basic_auth

PRED = ("allReduce(span = {previous: null, current: null}, x IN r | "
        "{previous: span.current, current: x.amount}, "
        "span.previous IS NULL OR span.previous < span.current)")


def q_allreduce_e1(k):
    quant = "+" if k == "unbounded" else f"{{{k},{k}}}"
    return ("CYPHER 25 MATCH (s:Account) (()-[r:TRANSFER]->()){q} (t:Account) "
            "WHERE {p} RETURN count(*) AS rows").format(q=quant, p=PRED)


def q_allreduce_e2(k):
    quant = "+" if k == "unbounded" else f"{{1,{k}}}"
    return ("CYPHER 25 MATCH (s:Account) "
            "CALL (s) {{ MATCH (s) (()-[r:TRANSFER]->()){q} (t:Account) "
            "WHERE {p} RETURN DISTINCT t }} RETURN count(*) AS rows").format(q=quant, p=PRED)


def recorded_counts(path, key):
    """{k: set(counts)} from an existing raw CSV, restricted to rows matching key."""
    out = {}
    if not os.path.exists(path):
        return out
    for r in csv.DictReader(open(path)):
        if all(r.get(c) == v for c, v in key.items()) and r["status"] == "ok" and r["count"]:
            out.setdefault(r["k"], set()).add(int(r["count"]))
    return out


def ms(x):
    return "" if x is None else round(x * 1000, 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, nargs="+", default=[100, 1000, 10000, 100000, 1000000])
    ap.add_argument("--density", type=float, nargs="+", default=[1.0, 5.0, 10.0])
    ap.add_argument("--datasets", nargs="+", default=["alpha", "otc", "collegemsg"])
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    if SUITE == "e1":
        configs = [(d, n) for d in a.density for n in a.nodes]
    else:
        configs = list(a.datasets)

    drv = GraphDatabase.driver(H.URI, auth=basic_auth(H.USER, H.PASS))
    hdr = (["query", "density", "nodes", "approach", "k"] if SUITE == "e1"
           else ["query", "dataset", "approach", "k"])
    hdr += ["build_ms", "query_trimmed_mean_ms", "query_median_ms", "count", "status",
            "runs_ms", "expected_counts", "check"]
    rows, problems = [], []

    def flush():
        tmp = a.out + ".tmp"
        with open(tmp, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(hdr)
            w.writerows(rows)
        os.replace(tmp, a.out)

    for cfg in configs:
        if SUITE == "e1":
            d, n = cfg
            label = f"N={n} D={d}"
            b = H.hard_build("native", n, d)
            qfn = q_allreduce_e1
            exp = recorded_counts(os.path.join(EXP, "results", f"e1_neo4j_density{int(d)}_raw.csv"),
                                  {"nodes": str(n), "density": str(d)})
            prefix = ["mono", d, n, "allreduce"]
        else:
            ds = cfg
            label = ds
            b = H.hard_build("native", ds)
            qfn = q_allreduce_e2
            src = os.path.join(EXP, "results", f"e2_neo4j_{ds}_raw.csv")
            exp = recorded_counts(src, {"dataset": ds})
            prefix = ["mono", ds, "allreduce"]
        print(f"\n=== {label}: native build {b}", flush=True)
        if b[0] != "ok":
            for k in H.K_VALUES:
                rows.append(prefix + [str(k), "", "", "", "", "bTO", "", "", ""])
            flush()
            continue
        with drv.session(database=H.DB) as s:
            t0 = time.perf_counter()
            res = H.sweep_k(s, qfn, f"allreduce/{label}")
            print(f"  sweep wall {time.perf_counter()-t0:.0f}s", flush=True)
        for k in H.K_VALUES:
            qmean, cnt, qmed, times = res[k]
            want = exp.get(str(k), set())
            if cnt is None:
                check = "n/a"
            elif not want:
                check = "no-reference"
            elif len(want) == 1 and cnt in want:
                check = "match"
            else:
                check = "MISMATCH"
                problems.append((label, k, cnt, sorted(want)))
            rows.append(prefix + [str(k), ms(b[1]), ms(qmean), ms(qmed),
                                  "" if cnt is None else cnt,
                                  "ok" if qmean is not None else "T.O.",
                                  ";".join(f"{t*1000:.3f}" for t in (times or [])),
                                  "|".join(map(str, sorted(want))), check])
            print(f"  k={k}: {ms(qmean)} ms count={cnt} [{check}]", flush=True)
        flush()

    drv.close()
    print("\nPROBLEMS:" if problems else "\nall recorded counts match", problems or "", flush=True)


if __name__ == "__main__":
    main()
