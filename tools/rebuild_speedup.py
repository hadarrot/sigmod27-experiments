#!/usr/bin/env python3
"""Rebuild a precise speedup CSV from a *_raw.csv (per-approach status is the source of
truth). Lets us re-derive exact labels for runs produced before the label change, without
re-running. Usage: python3 rebuild_speedup.py <raw.csv> <out_speedup.csv>"""
import csv, sys

KS = ["2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "unbounded"]
SH = {"T.O.": "TO", "OOM": "OOM"}


def num(x):
    try:
        return float(x)
    except (ValueError, TypeError):
        return None


def rebuild(raw_path, out_path):
    rows = list(csv.DictReader(open(raw_path)))
    R = {(r["approach"], int(r["nodes"]), r["k"]): r for r in rows}
    nodes = sorted({int(r["nodes"]) for r in rows})
    qtype, dens = rows[0]["query"], rows[0]["density"]
    out = [["query", "density", "nodes", "approach", "build_ms"] + KS]
    for n in nodes:
        for ap in ("ean", "leveled"):
            tb = R.get((ap, n, "2"), {}).get("build_ms", "")
            line = [qtype, dens, n, ap, tb]
            for k in KS:
                tr, nr = R.get((ap, n, k), {}), R.get(("native", n, k), {})
                ts, ns = tr.get("status", "T.O."), nr.get("status", "T.O.")
                qx, nq = num(tr.get("query_trimmed_mean_ms")), num(nr.get("query_trimmed_mean_ms"))
                tbuild = num(tr.get("build_ms")) or 0.0
                if ts == "ok" and ns == "ok" and qx is not None and nq is not None:
                    denom = tbuild + qx
                    line.append(f"{nq/denom:.2f}" if denom > 0 else "inf")
                elif ts == "ok":
                    line.append("∞")
                elif ns == "ok":
                    line.append(ts)
                else:
                    line.append(f"{SH.get(ts, ts)}+{SH.get(ns, ns)}")
            out.append(line)
    with open(out_path, "w", newline="") as f:
        csv.writer(f).writerows(out)
    print("wrote", out_path)


if __name__ == "__main__":
    rebuild(sys.argv[1], sys.argv[2])
