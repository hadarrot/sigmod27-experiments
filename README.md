# Experiments — Compiling Path Constraints into Property Graphs

Empirical study for the paper: some path constraints (e.g. *"edge values strictly increase
along the path"*) can't be expressed in standard graph pattern matching (GQL / SQL-PGQ /
Cypher), so engines fall back to **generate-then-filter**, which explodes for long paths. We
**transform the input graph** so the same query becomes plain **reachability**, and measure
when that pays off.

## The three approaches

Same query — *"is there a path of length k with strictly increasing edge amounts"* (`Q_mono`):

| Approach | Idea | Query |
|----------|------|-------|
| **Native** | query the input graph directly (generate-then-filter baseline) | `(s)-[:TRANSFER*k..k]->(t)` + `WHERE` on consecutive amounts |
| **EAN** (Edge-as-Node) | each edge becomes an `Event` node; constraint checked inline; one graph reused for any query | `(:Event)-[:IN_]->(:Account)-[:OUT]->(:Event) WHERE n.amount < m.amount` |
| **Leveled** | pre-compute a "stages" graph where `LIFT` edges exist only between increasing amounts | reachability `(:Leveled_Stage{level:-1})-[:LIFT*k..k]->(:Leveled_Stage)` |

Metric = **Speedup vs Native** = `Latency_native / (Build + Query)`. Each query runs **10×
cold** (plan cache cleared); reported value = **trimmed mean** (drop fastest + slowest). 60 s
cap per build stage and per query.

## Experiments

- **E1 — synthetic (gMark):** `k ∈ {2,4,…,1024, unbounded}`, `N ∈ {10²…10⁶}`, density
  `D ∈ {1,5,10}`. *Counts* the constrained paths. **Neo4j + Kùzu.**
- **E2 — real data:** Bitcoin Alpha (3.8k/24k) and OTC (5.9k/36k) trust networks (SNAP);
  edge **rating** `[-10,+10]` is the ordered amount. Measures **reachability** — distinct
  `(source,target)` pairs joined by a strictly-increasing path of length `1..k`. **Neo4j.**
  Also **CollegeMsg** (1.9k/60k, SNAP), private messages at UC Irvine, with each message's
  **calendar day** (unix time // 86400, 193 distinct values) as the ordered value.
- **allReduce:** every E1 and E2 configuration re-run on Neo4j with Cypher 25's
  `allReduce()` as a further baseline (same answers and path-length semantics as Native),
  plus `PROFILE` plans showing where it prunes, on Alpha and the running example
  (`plans_full.txt`) and on OTC, CollegeMsg and one E1 graph per density (`plans_all_full.txt`).

## Repository contents

```
e1_breakeven_neo4j.py   E1 runner (Neo4j)
e1_breakeven_kuzu.py    E1 runner (Kùzu, embedded) — reuses the Neo4j runner's
                        generate_edges/dp_counts/grids (keep both files together)
e2_realworld_neo4j.py   E2 runner (Neo4j) — Bitcoin Alpha/OTC and CollegeMsg
allreduce/              allReduce() runner (E1 + E2), plan profiler, run_suite.sh
plots-code/             paper figures (figures.py, fig_real3.py, fig_allreduce.py)
test_leveled_opt.py     test: optimized Leveled build == naive MERGE build (counts)
gmark/                  bundled graph generator (source + arm64 binary); no clone needed
results/                CSVs from the laptop runs — the numbers the paper reports
cluster_results/        the same suite re-run on a 32-core / 512 GB compute cluster
tools/                  gen_dashboard_data.py (results -> dashboard), rebuild_speedup.py
.github/workflows/      regenerates the dashboard data when results change
```

## Setup

```bash
pip install neo4j==5.28.2 kuzu==0.11.3   # neo4j needed even for Kùzu-only (shared imports)
export GMARK_DIR=$(pwd)/gmark            # bundled generator; non-arm64: cd gmark/src && make
export NEO4J_URI=bolt://localhost:7687 NEO4J_USER=neo4j NEO4J_PASS=*** NEO4J_DB=neo4j
```

**Neo4j must be 2025.10.1, Enterprise, with a 4 GB heap and 4 GB page cache.** All three
matter: a newer version is slower on the deep var-length query, Community is *faster* than
Enterprise on it, and a default-size instance (~1 GB heap) times out earlier. Any of these
flips individual cells. Set memory in `conf/neo4j.conf` (`server.memory.heap.max_size=4G`,
`server.memory.pagecache.size=4G`) and restart. Python 3.13.5.

## ⚠️ Keep the machine awake (`caffeinate`)

Query timeouts count **wall-clock time (which includes sleep)**, but the timer that *records*
runtime pauses during sleep — so a query running when the host idle-sleeps is **falsely killed
at 60 s**, producing spurious `T.O.` cells. **Block sleep, keep the lid open, stay on AC.**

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

# E2 (Neo4j) — downloads the SNAP datasets on first run (cached in $BITCOIN_CACHE)
python3 e2_realworld_neo4j.py
python3 e2_realworld_neo4j.py --datasets alpha --approaches native leveled --validate
python3 e2_realworld_neo4j.py --datasets collegemsg

# allReduce (Neo4j, Cypher 25) — E1 grid + real graphs, then the plan profiles;
# writes results/allreduce/, checking every count against the recorded results
bash allreduce/run_suite.sh
AR_SUITE=e2 python3 allreduce/run_allreduce.py --datasets collegemsg --out /tmp/ar.csv

# Figures
python3 plots-code/fig_real3.py latency_vs_k_real_3.png
python3 plots-code/fig_allreduce.py allreduce_latency.png
```

Shared flags: `--nodes`, `--density`, `--approaches {native,ean,leveled}`, `--constraints
{mono}`, `--validate`, `--out`. E2 uses `--datasets {alpha,otc,collegemsg}` / `--out-dir` and writes one
table per dataset, with `nodes`/`edges` instead of `density`/`N` and the Leveled start-sentinel
at `level=-100` (ratings can be negative).

**CSV cell grammar:** **number** = speedup · `∞` = native timed out, transform succeeded ·
`qTO`/`bTO` = transform **query**/**build** timed out (native fine) · `X+Y` = both failed.
Exact per-approach status is in the matching `*_raw.csv`. Kùzu output is byte-identical to
Neo4j's, so both drop into `results/`.

**Kùzu specifics** (auto-handled): no Quantified Path Patterns → EAN is unrolled and only
expressible for `k ≤ 8`; recursion caps at 30 hops → longer `k` via chained `TRAIL` segments;
the Leveled build is bounded by `BUILD_BUDGET` (1800 s) so a pathological transform records
`bTO` instead of hanging.

## Correctness & notes

- **Validation:** every query is gated against a local **DP ground-truth oracle** — all three
  approaches must return identical counts before timing is reported. Neo4j var-length /
  quantified patterns use **trail semantics** (no repeated relationship), honored by all three.
- **Early-stop:** once two *consecutive* bounded `k` time out, longer bounded `k` are marked
  T.O. without running; the unbounded query is always measured.
- **Leveled build:** one *per-constraint* graph, reused across all `k`; computed in Python +
  bulk-loaded (~26× faster than the naive per-edge `MERGE`, verified identical counts).
- **Index constraints are required, not an optimization.** Every Neo4j build creates a
  uniqueness constraint (`acc_id`, `ean_acc_id`, `ls_sid`) before bulk-loading. Without it the
  edge load is O(N·E) and the *build* explodes (T.O. at N=10⁵) even though the query is fine.
  Build time sits in the speedup denominator, so a missing index corrupts every EAN number.
- **Expected failures:** Native/EAN `count(p)` can exhaust heap / time out at large `N` — that
  *is* the result the experiments demonstrate.
