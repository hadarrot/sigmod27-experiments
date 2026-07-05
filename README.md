# SIGMOD'27 Experiments — Compiling Path Constraints into Property Graphs

Empirical study for the SIGMOD'27 paper: some path constraints (e.g. *"edge values
strictly increase along the path"*) can't be expressed efficiently in standard graph
pattern matching (GQL / SQL-PGQ / Cypher), so engines fall back to
**generate-then-filter**, which explodes for long paths. We **transform the input
graph** so the same query becomes a plain **reachability** check, and measure when
that pays off.

## The three approaches

Same query — *"is there a path of length k with strictly increasing edge amounts"*
(`Q_mono`) — under three representations:

| Approach | Idea | Query |
|----------|------|-------|
| **Native** | query the input graph directly (generate-then-filter baseline) | `(s)-[:TRANSFER*k..k]->(t)` + `WHERE` on consecutive amounts |
| **EAN** (Edge-as-Node) | each edge becomes an `Event` node; constraint checked inline; one graph reused for any query | `(:Event)-[:IN_]->(:Account)-[:OUT]->(:Event) WHERE n.amount < m.amount` |
| **Leveled** | pre-compute a "stages" graph where `LIFT` edges exist only between increasing amounts | reachability `(:Leveled_Stage{level:-1})-[:LIFT*k..k]->(:Leveled_Stage)` |

Metric = **Speedup vs Native** = `Latency_native / (Build + Query)`. Each query runs
**10× cold** (plan cache cleared); reported value = **trimmed mean** (drop fastest +
slowest). 60 s cap per build stage and per query. A `*_raw.csv` keeps every approach's
build/query times + counts, so transforms keep their runtime even at the `∞` cells.

## Experiments

- **E1 — synthetic (gMark):** `k ∈ {2,4,…,1024, unbounded}`, `N ∈ {10²…10⁶}`, density
  `D ∈ {1,5,10}`. *Counts* the constrained paths. **Implemented on Neo4j + Kùzu.**
- **E2 — real data:** Bitcoin Alpha (3.8k/24k) and OTC (5.9k/36k) trust networks
  (Kumar et al. 2016, SNAP); edge **rating** `[-10,+10]` is the ordered amount. Measures
  **reachability** — distinct `(source,target)` pairs joined by a strictly-increasing
  path of length `1..k`. **Implemented on Neo4j.**

## Repository contents

```
e1_breakeven_neo4j.py   E1 runner (Neo4j)
e1_breakeven_kuzu.py    E1 runner (Kùzu, embedded) — reuses the Neo4j runner's
                        generate_edges/dp_counts/grids (keep both files together)
e2_realworld_neo4j.py   E2 runner (Neo4j) — real Bitcoin graphs
test_leveled_opt.py     test: optimized Leveled build == naive MERGE build (counts)
gmark/                  bundled graph generator (source + arm64 test binary); no clone needed
results/                CSVs + dashboard data
```

## Setup

```bash
pip install neo4j kuzu            # neo4j needed even for Kùzu-only (shared imports)
export GMARK_DIR=$(pwd)/gmark     # bundled generator; non-arm64: cd gmark/src && make
# Neo4j runners also need a running Neo4j 5.x + these:
export NEO4J_URI=bolt://localhost:7687 NEO4J_USER=neo4j NEO4J_PASS=*** NEO4J_DB=neo4j
```

## ⚠️ Keep the machine awake (`caffeinate`)

Query timeouts count **wall-clock time (which includes sleep)**, but the timer that
*records* runtime pauses during sleep — so a query running when the host idle-sleeps
(common on battery) is **falsely killed at 60 s**, producing spurious `T.O.` cells and
noisy speedups. **Always block sleep, keep the lid open, stay on AC.** Applies to every
runner (Neo4j/Kùzu, E1/E2):

```bash
python3 e1_breakeven_kuzu.py --density 10 & RUN=$!
caffeinate -dimsu -w "$RUN"     # waits for that PID, auto-releases when done
wait "$RUN"
```

## Running

```bash
# E1 (Neo4j) — full grid, a focused slice, or with the DP-oracle check
python3 e1_breakeven_neo4j.py
python3 e1_breakeven_neo4j.py --nodes 100 1000 10000 --density 1.0 --approaches native leveled
python3 e1_breakeven_neo4j.py --nodes 100 1000 --density 1.0 --validate

# E1 (Kùzu) — embedded, no server; only GMARK_DIR needed
GMARK_DIR=$(pwd)/gmark python3 e1_breakeven_kuzu.py --density 5 --validate

# E2 (Neo4j) — downloads the SNAP Bitcoin datasets on first run (cached in $BITCOIN_CACHE)
python3 e2_realworld_neo4j.py
python3 e2_realworld_neo4j.py --datasets alpha --approaches native leveled --validate
```

Shared flags: `--nodes`, `--density`, `--approaches {native,ean,leveled}`,
`--constraints {mono}`, `--validate`, `--out`. E2 uses `--datasets {alpha,otc}` /
`--out-dir` and writes one table per dataset (`results/e2_neo4j_{alpha,otc}.csv`), with
`nodes`/`edges` instead of `density`/`N` and the Leveled start-sentinel at `level=-100`
(ratings can be negative).

**CSV cell grammar:** **number** = speedup · `∞` = native timed out, transform succeeded ·
`qTO`/`bTO` = transform **query**/**build** timed out (native fine) · `X+Y` = both failed
(e.g. `qTO+TO`). Exact per-approach status is in the matching `*_raw.csv`. Kùzu output is
byte-identical to Neo4j's, so both drop into `results/` and the dashboard.

**Kùzu specifics** (auto-handled by the script): no Quantified Path Patterns → EAN is
unrolled and only expressible for `k ≤ 8`; recursion caps at 30 hops → longer `k` via
chained `TRAIL` segments; the Leveled build is bounded by `BUILD_BUDGET` (1800 s, same as
Neo4j) so a pathological transform records `bTO` instead of hanging.

## Correctness & notes

- **Validation:** every query is gated against a local **DP ground-truth oracle** — all
  three approaches must return identical counts before timing is reported. Neo4j
  var-length / quantified patterns use **trail semantics** (no repeated relationship),
  honored by all three.
- **Early-stop:** once two *consecutive* bounded `k` time out, longer bounded `k` are
  marked T.O. without running (their cost only grows); the unbounded query is always
  measured.
- **Leveled build:** one *per-constraint* graph (the `LIFT` rule encodes the operator),
  reused across all `k`; computed in Python + bulk-loaded (~26× faster than the naive
  per-edge `MERGE`, verified identical counts).
- **Expected failures:** Native/EAN `count(p)` can exhaust heap / time out at large `N` —
  that *is* the result the experiments demonstrate.
