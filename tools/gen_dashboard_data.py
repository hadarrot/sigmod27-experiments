#!/usr/bin/env python3
"""Generate the dashboard's data.js from the result CSVs in results/.
Prints the JS to stdout. Kept in sync with the vldb27-dashboard schema."""
import csv, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, "results")
SPEEDUP = os.path.join(RES, "e1_neo4j_density1.csv")
RAW = os.path.join(RES, "e1_neo4j_density1_raw.csv")

KS = ["2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "unbounded"]
NS = [100, 1000, 10000, 100000, 1000000]

raw, build = {}, {}
with open(RAW) as f:
    for r in csv.DictReader(f):
        ap, n, k = r["approach"], int(r["nodes"]), r["k"]
        ok = r["status"] == "ok" and r["query_trimmed_mean_ms"]
        raw[(ap, n, k)] = float(r["query_trimmed_mean_ms"]) if ok else None
        build[(ap, n)] = float(r["build_ms"]) if r["build_ms"] else None

sp = {}
with open(SPEEDUP) as f:
    for r in csv.DictReader(f):
        ap, n = r["approach"], int(r["nodes"])
        for k in KS:
            v = r[k]
            sp[(ap, n, k)] = None if v in ("∞", "T.O.", "T.O.both") else float(v)

ql = lambda ap, n: [raw.get((ap, n, k)) for k in KS]
spl = lambda ap, n: [sp.get((ap, n, k)) for k in KS]

nat_sp = {n: [1.0 if raw.get(("native", n, k)) is not None else None for k in KS] for n in NS}
nat_to_k = {}
for n in NS:
    for k in KS:
        if raw.get(("native", n, k)) is None:
            nat_to_k[n] = k
            break

DATA = {
    "ks": KS, "ns": NS,
    "query": {str(n): {"native": ql("native", n), "EAN": ql("ean", n), "leveled": ql("leveled", n)} for n in NS},
    "speedup": {str(n): {"EAN": spl("ean", n), "leveled": spl("leveled", n), "native": nat_sp[n]} for n in NS},
    "build": {"native": [build.get(("native", n)) for n in NS],
              "EAN": [build.get(("ean", n)) for n in NS],
              "leveled": [build.get(("leveled", n)) for n in NS]},
    "nat_to_k": {str(n): nat_to_k.get(n) for n in NS},
}
sys.stdout.write("const DATA=" + json.dumps(DATA) + ";\n")
