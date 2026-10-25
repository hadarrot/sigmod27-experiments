#!/usr/bin/env python3
"""Generate the dashboard's data.js from the result CSVs.

Emits `const DATASETS={<hardware>: <DATA>, ...}` plus `const DATA=<default>` (the
first hardware present, for back-compat). Each hardware is one results directory:
  laptop -> results/          (authoritative for the paper)
  cluster -> cluster_results/ (32-core / 512G compute node) if present
Auto-detects which (engine, density) runs exist per directory (files named
`e1_<engine>_density<d>.csv` + `..._raw.csv`). Missing combos/dirs are left out so
the dashboard shows a TODO placeholder. Prints the JS to stdout."""
import csv, json, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# hardware key -> results directory (relative to repo root). Order matters: the
# first one present becomes the default `DATA`.
HARDWARE = [
    ("laptop", "results"),
    ("moriah", "cluster_results"),
]

KS = ["2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "unbounded"]
NS = [100, 1000, 10000, 100000, 1000000]
ENGINES = ["neo4j", "kuzu"]
DENSITIES = [1, 5, 10]


def load_run(RES, engine, d):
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


# ---------------- E2 (real-world Bitcoin) ----------------
E2_DATASETS = [("alpha", "Bitcoin Alpha"), ("otc", "Bitcoin OTC"), ("collegemsg", "CollegeMsg (days)")]


def load_e2(RES, dataset, engine="neo4j"):
    """One real-world dataset: same shape as an E1 N-slice (per-approach lists over
    KS), so the dashboard can reuse the E1 line/heatmap renderers."""
    sp_file = os.path.join(RES, f"e2_{engine}_{dataset}.csv")
    raw_file = os.path.join(RES, f"e2_{engine}_{dataset}_raw.csv")
    if not (os.path.exists(sp_file) and os.path.exists(raw_file)):
        return None

    qmean, qmed, build, nodes, edges = {}, {}, {}, None, None
    with open(raw_file) as f:
        for r in csv.DictReader(f):
            ap, k = r["approach"], r["k"]
            nodes, edges = int(r["nodes"]), int(r["edges"])
            ok = r["status"] == "ok" and r["query_trimmed_mean_ms"]
            qmean[(ap, k)] = float(r["query_trimmed_mean_ms"]) if ok else None
            qmed[(ap, k)] = float(r["query_median_ms"]) if ok and r["query_median_ms"] else None
            build[ap] = float(r["build_ms"]) if r["build_ms"] and r["build_ms"] != "OOM" else None

    sp, lbl = {}, {}
    with open(sp_file) as f:
        for r in csv.DictReader(f):
            ap = r["approach"]
            for k in KS:
                v = r.get(k, "")
                lbl[(ap, k)] = v
                try:
                    sp[(ap, k)] = float(v)
                except (ValueError, TypeError):
                    sp[(ap, k)] = None

    nat_to_k = None
    for k in KS:
        if qmean.get(("native", k)) is None:
            nat_to_k = k
            break

    def lst(d2, ap):
        return [d2.get((ap, k)) for k in KS]

    return {
        "nodes": nodes, "edges": edges,
        "qmean": {"native": lst(qmean, "native"), "EAN": lst(qmean, "ean"), "leveled": lst(qmean, "leveled")},
        "qmedian": {"native": lst(qmed, "native"), "EAN": lst(qmed, "ean"), "leveled": lst(qmed, "leveled")},
        "speedup": {"EAN": lst(sp, "ean"), "leveled": lst(sp, "leveled"),
                    "native": [1.0 if qmean.get(("native", k)) is not None else None for k in KS]},
        "label": {"EAN": [lbl.get(("ean", k), "") for k in KS],
                  "leveled": [lbl.get(("leveled", k), "") for k in KS]},
        "build": {"native": build.get("native"), "EAN": build.get("ean"), "leveled": build.get("leveled")},
        "nat_to_k": nat_to_k,
    }


def build_data(RES):
    """Build the full DATA object for one results directory, or None if the
    directory is absent/empty (so the dashboard shows a placeholder)."""
    if not os.path.isdir(RES):
        return None
    runs = {}
    for e in ENGINES:
        for d in DENSITIES:
            r = load_run(RES, e, d)
            if r is not None:
                runs[f"{e}|{d}"] = r

    btc_runs, btc_meta = {}, []
    for key, name in E2_DATASETS:
        r = load_e2(RES, key)
        if r is not None:
            btc_runs[key] = r
            btc_meta.append({"key": key, "name": name, "nodes": r["nodes"], "edges": r["edges"]})

    if not runs and not btc_runs:
        return None

    bitcoin = {"status": "done" if btc_runs else "todo",
               "order": [m["key"] for m in btc_meta],
               "meta": {m["key"]: m for m in btc_meta},
               "runs": btc_runs,
               "datasets": ["Bitcoin Alpha (3.8k / 24k)", "Bitcoin OTC (5.9k / 36k)", "CollegeMsg, days (1.9k / 60k)"]}
    return {
        "ks": KS, "ns": NS, "engines": ENGINES, "densities": DENSITIES,
        "runs": runs, "available": sorted(runs.keys()),
        "bitcoin": bitcoin,
    }


datasets = {}
for hw, subdir in HARDWARE:
    d = build_data(os.path.join(ROOT, subdir))
    if d is not None:
        datasets[hw] = d

default_hw = next((hw for hw, _ in HARDWARE if hw in datasets), None)
out = "const DATASETS=" + json.dumps(datasets) + ";\n"
# back-compat: `DATA` = the default hardware's payload (first present in HARDWARE order)
out += "const DATA=" + (json.dumps(datasets[default_hw]) if default_hw else "null") + ";\n"
out += "const DEFAULT_HW=" + json.dumps(default_hw) + ";\n"
sys.stdout.write(out)
