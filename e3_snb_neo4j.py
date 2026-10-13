#!/usr/bin/env python3
"""E3 - the E2 harness run on LDBC SNB Interactive v1.

Added for the SIGMOD'27 revision (R2.O3, R4.O3). This file deliberately
contains NO measurement code: it imports the E2 harness and swaps only the
graph source, so builds, queries, timeouts, budgets, trimmed means and CSV
emission are byte-for-byte the same code path E2 uses.

Graph:  the person_knows_person subgraph of LDBC SNB Interactive v1
        (Datagen v1.0.0, CsvComposite-LongDateFormatter).
Value:  creationDate, so the query asks for a time-respecting chain of
        friendships - the same increasing-value query shape as E2.

Datasets are downloaded by e3/download_snb.sh into data/sf<SF>/extracted/.

Usage:
    python3 e3_snb_neo4j.py --scale-factors 0.1 0.3 1 3 10
"""
import argparse
import csv
import os
import sys

import e2_realworld_neo4j as e2

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")

# The harness builds each graph in a SUBPROCESS. macOS spawns, so the child
# re-imports this module rather than inheriting a runtime patch. The swap must
# therefore happen at import time, driven by an environment variable the child
# inherits - otherwise the child calls the real Bitcoin loader, raises KeyError,
# and the harness reports it as a build timeout.


def snb_edges(sf):
    """Return (src, dst, creationDate) for the person_knows_person subgraph.

    creationDate is a millisecond epoch, i.e. a near-distinct ordered value.
    That is the point of the experiment: it is the opposite extreme from
    Bitcoin's ~20 distinct ratings, and it is what drives Leveled's blowup.
    """
    base = os.path.join(DATA, f"sf{sf}", "extracted")
    hits = []
    for dirpath, _dirnames, filenames in os.walk(base):
        for fn in filenames:
            if fn.startswith("person_knows_person") and fn.endswith(".csv"):
                hits.append(os.path.join(dirpath, fn))
    if not hits:
        raise SystemExit(f"no person_knows_person CSV under {base} - run e3/download_snb.sh {sf}")

    edges = []
    for path in sorted(hits):
        with open(path, newline="") as f:
            r = csv.reader(f, delimiter="|")
            header = next(r, None)
            if header and not header[0].lstrip("-").isdigit():
                pass          # real header row, already consumed
            else:
                f.seek(0)
                r = csv.reader(f, delimiter="|")
            for row in r:
                if len(row) < 3:
                    continue
                try:
                    u, v, t = int(row[0]), int(row[1]), int(row[2])
                except ValueError:
                    continue
                edges.append((u, v, t))
    return edges


def _install(sf):
    """Point the E2 harness at SNB scale factor `sf`. Only the graph source changes."""
    name = f"sf{sf}"
    e2.DATASETS = {name: None}
    e2.load_bitcoin = lambda dataset, _sf=sf: snb_edges(_sf)
    return name


_SF = os.environ.get("E3_SF")
if _SF:
    _install(_SF)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale-factors", nargs="+", required=True)
    ap.add_argument("--approaches", nargs="+", default=["native", "ean", "leveled"],
                    choices=["native", "ean", "leveled"])
    ap.add_argument("--out-dir", default=os.path.join(ROOT, "results"))
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)

    for sf in args.scale_factors:
        os.environ["E3_SF"] = str(sf)      # inherited by spawned build children
        name = _install(sf)

        sys.argv = ["e2_realworld_neo4j.py",
                    "--datasets", name,
                    "--approaches", *args.approaches,
                    "--out-dir", args.out_dir]
        print(f"\n########## E3  SNB {name} ##########", flush=True)
        e2.main()

        # E2 names its output after the dataset; give the files their E3 names.
        for kind in ("", "_raw"):
            src = os.path.join(args.out_dir, f"e2_neo4j_{name}{kind}.csv")
            dst = os.path.join(args.out_dir, f"e3_snb_{name}{kind}.csv")
            if os.path.exists(src):
                os.replace(src, dst)
                print(f"wrote {dst}", flush=True)


if __name__ == "__main__":
    main()
