#!/usr/bin/env python3
"""Generate the dashboard's data.js from the result CSVs in results/.

Auto-detects which (engine, density) runs exist (files named
`e1_<engine>_density<d>.csv` + `..._raw.csv`). Missing combos are left out so the
dashboard shows a TODO placeholder. Prints the JS to stdout."""
import csv, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RES = os.path.join(ROOT, "results")

KS = ["2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "unbounded"]
NS = [100, 1000, 10000, 100000, 1000000]
ENGINES = ["neo4j", "kuzu"]
DENSITIES = [1, 5, 10]


def load_run(engine, d):
    sp_file = os.path.join(RES, f"e1_{engine}_density{d}.csv")
    raw_file = os.path.join(RES, f"e1_{engine}_density{d}_raw.csv")
    if not (os.path.exists(sp_file) and os.path.exists(raw_file)):
        return None

    qmean, qmed, build = {}, {}, {}
    with open(raw_file) as f:
        for r in csv.DictReader(f):
            ap, n, k = r["approach"], int(r["nodes"]), r["k"]
            ok = r["status"] == "ok" and r["query_trimmed_mean_ms"]
            qmean[(ap, n, k)] = float(r["query_trimmed_mean_ms"]) if ok else None
            qmed[(ap, n, k)] = float(r["query_median_ms"]) if ok and r["query_median_ms"] else None
            build[(ap, n)] = float(r["build_ms"]) if r["build_ms"] and r["build_ms"] != "OOM" else None

    sp, lbl = {}, {}
    with open(sp_file) as f:
        for r in csv.DictReader(f):
            ap, n = r["approach"], int(r["nodes"])
            for k in KS:
                v = r.get(k, "")
                lbl[(ap, n, k)] = v        # exact label (number / ∞ / T.O. / OOM / TO+OOM ...)
                try:                       # any non-numeric label -> no finite speedup
                    sp[(ap, n, k)] = float(v)
                except (ValueError, TypeError):
                    sp[(ap, n, k)] = None

    def by_n(d3):
        return {str(n): {"native": [d3.get(("native", n, k)) for k in KS],
                         "EAN": [d3.get(("ean", n, k)) for k in KS],
                         "leveled": [d3.get(("leveled", n, k)) for k in KS]} for n in NS}

    nat_to_k = {}
    for n in NS:
        for k in KS:
            if qmean.get(("native", n, k)) is None:
                nat_to_k[n] = k
                break

    return {
        "qmean": by_n(qmean),
        "qmedian": by_n(qmed),
        "speedup": {str(n): {"EAN": [sp.get(("ean", n, k)) for k in KS],
                             "leveled": [sp.get(("leveled", n, k)) for k in KS],
                             "native": [1.0 if qmean.get(("native", n, k)) is not None else None for k in KS]}
                    for n in NS},
        "label": {str(n): {"EAN": [lbl.get(("ean", n, k), "") for k in KS],
                           "leveled": [lbl.get(("leveled", n, k), "") for k in KS]} for n in NS},
        "build": {"native": [build.get(("native", n)) for n in NS],
                  "EAN": [build.get(("ean", n)) for n in NS],
                  "leveled": [build.get(("leveled", n)) for n in NS]},
        "nat_to_k": {str(n): nat_to_k.get(n) for n in NS},
    }


runs = {}
for e in ENGINES:
    for d in DENSITIES:
        r = load_run(e, d)
        if r is not None:
            runs[f"{e}|{d}"] = r

DATA = {
    "ks": KS, "ns": NS, "engines": ENGINES, "densities": DENSITIES,
    "runs": runs, "available": sorted(runs.keys()),
    "bitcoin": {"datasets": ["Bitcoin Alpha (3.8k / 24k)", "Bitcoin OTC (5.9k / 36k)"],
                "status": "todo"},
}
sys.stdout.write("const DATA=" + json.dumps(DATA) + ";\n")
