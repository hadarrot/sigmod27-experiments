# VLDB'27 Experiments — Constrained Path Traversal in GQL

Empirical study for the VLDB'27 paper on **constrained path traversal**: some path
constraints (e.g. *"edge values strictly increase along the path"*) cannot be
expressed efficiently in standard graph pattern matching (GQL / SQL-PGQ / Cypher).
Engines fall back to a **generate-then-filter** strategy that explodes for long
paths. We instead **transform the input graph** so the same query becomes a plain
**reachability** check, and measure when this pays off.

## The three approaches

Same semantic query — *"is there a path of length k where edge amounts strictly
increase"* (`Q_mono`) — under three graph representations:

| Approach | Idea | Query |
|----------|------|-------|
| **Native** | query the input graph directly (the RA / generate-then-filter baseline) | `(s)-[:TRANSFER*k..k]->(t)` + list-comprehension `WHERE` on consecutive amounts |
| **EAN** (Edge-as-Node) | each edge becomes an `Event` node; constraint checked inline; **one graph reused for any query** | quantified motif `(:Event)-[:IN_]->(:Account)-[:OUT]->(:Event) WHERE n.amount < m.amount` |
| **Leveled** | pre-compute a "stages" graph where `LIFT` edges exist only between increasing amounts; constraint baked into structure | reachability `(:Leveled_Stage{level:-1})-[:LIFT*k..k]->(:Leveled_Stage)` |

## Research questions (planning)

1. **Pattern level vs RA / break-even** — does transforming the graph beat native
   generate-then-filter, and at what path length `k` does it pay off (including
   build cost)? How do graph size `N` and density `D` move the crossover, and when
   does native break entirely (timeout / OOM)?
2. **EAN vs Leveled** — which transformation wins and under what conditions,
   separating build cost from query cost?
3. **Real-world data** — do the synthetic findings hold on real graphs
   (Bitcoin Alpha, Bitcoin OTC)?

## Experiments

- **E1 — synthetic (gMark):** vary path length `k ∈ {2,4,…,1024, unbounded}`,
  graph size `N ∈ {10²…10⁶}`, density `D ∈ {1, 5, 10}`. Metric = **Speedup vs
  Native** = `Latency_native / (Build + Query)`, with build and query also reported
  separately. Each query is run **10× cold** (query-plan cache cleared before each
  run); the reported number is the **trimmed mean** (drop the fastest + slowest,
  average the rest). 60s timeout per build stage and per query. A second `*_raw.csv`
  keeps, for *every* approach and `k`, the trimmed mean **and median** query time plus
  the build time — so the transforms retain their runtime even where Native times out
  (the `∞` cells).
- **E2 — real data:** Bitcoin Alpha (3.8k nodes / 24k edges) and Bitcoin OTC
  (5.9k / 36k), the signed trust-rating networks from Kumar et al. 2016 (SNAP).
  Same 3 approaches, `Q_mono`, `k ∈ {2,…,1024, unbounded}` — does the synthetic
  E1 break-even story hold on real, messy topologies? The edge **rating**
  (an integer in `[-10, +10]`) is the amount the constraint orders on. Unlike E1
  (which *counts* the constrained paths), E2 measures **reachability** — the number
  of distinct `(source, target)` account pairs joined by a strictly-increasing path
  of length `1..k`. Real Bitcoin has only ~20
  distinct ratings but is dense, so the number of increasing *paths* explodes and
  counting them times out for *every* approach (including Leveled); the cumulative
  `*1..k` + `count(DISTINCT)` reachability form lets Neo4j prune the var-length
  expansion, which is exactly the Leveled transform's structural advantage.

Currently implemented: **E1 on Neo4j + Kùzu** and **E2 on Neo4j**.

## Repository contents

```
e1_breakeven_neo4j.py     E1 runner (Neo4j): builds Native/EAN/Leveled, times queries, prints speedup tables
e1_breakeven_kuzu.py      E1 runner (Kùzu, embedded): same experiment & CSV format; reuses the Neo4j
                          runner's generate_edges/dp_counts/grids (imports them — keep both files together)
e2_realworld_neo4j.py     E2 runner (Neo4j): same machinery on real Bitcoin Alpha/OTC graphs
test_leveled_opt.py       correctness/perf test for the optimized Leveled build vs the naive MERGE build
gmark/                    bundled graph generator (source + arm64 `test` binary + use-cases); no external clone needed
```

## Requirements

- Python 3.10+. For Neo4j: `pip install neo4j`. For Kùzu: `pip install kuzu`
  (tested with 0.11.x). The Kùzu runner imports shared helpers from
  `e1_breakeven_neo4j.py`, which `import`s the `neo4j` package at module load —
  so `pip install neo4j` is needed even for a Kùzu-only run.
- A running **Neo4j** instance (tested with 5.x) — only for the Neo4j runners.
- **gMark** is **bundled** in `gmark/` (no external clone needed). It ships the
  source + an arm64 `test` binary; on other platforms rebuild it with
  `cd gmark/src && make`. The runner calls `test` and writes a `transfers.xml`
  schema to set density via out-degree (so `E = D·N`).

## Setup

Configure via environment variables (no credentials are committed):

```bash
export NEO4J_URI=bolt://localhost:7687
export NEO4J_USER=neo4j
export NEO4J_PASS=your_password
export NEO4J_DB=neo4j
export GMARK_DIR=$(pwd)/gmark         # the bundled generator (dir with src/test + use-cases/)
```

## ⚠️ Keep the machine awake (`caffeinate`)

**Always run these experiments with the machine prevented from sleeping** — on a
laptop especially. Query timeouts are measured in **wall-clock time, which keeps
counting while the machine sleeps**, but the timer used to *record* a query's
runtime pauses during sleep. So if the host sleeps (or idle-sleeps on battery)
while a query is running, that query is **falsely killed at the 60 s cap** even
though it would have finished in a second or two — producing **spurious `T.O.`
cells and noisy speedups**. This bites any query slow enough to straddle a sleep
boundary; faster ones finish inside an awake window and look fine, so the
corruption is easy to miss.

On macOS, wrap every run so sleep is blocked until the experiment process exits:

```bash
# start the run in the background, then pin the Mac awake until it finishes
python3 e1_breakeven_kuzu.py --density 10 & RUN=$!
caffeinate -dimsu -w "$RUN"        # -w waits for that PID, releases automatically
wait "$RUN"
```

Also **keep the lid open** (clamshell forces sleep regardless of `caffeinate`)
and ideally **stay on AC power**. This applies to **all** vldb27 runners — Neo4j
and Kùzu, E1 and E2 — anything whose results depend on timing.

## Running E1

```bash
# full grid (all approaches, all sizes, density 1/5/10)
python3 e1_breakeven_neo4j.py

# a focused slice: density 1, Native + Leveled, only Q_mono, N up to 10^4
python3 e1_breakeven_neo4j.py --nodes 100 1000 10000 \
        --density 1.0 --approaches native leveled --constraints mono

# add --validate to check counts against a DP ground-truth oracle
python3 e1_breakeven_neo4j.py --nodes 100 1000 --density 1.0 --validate
```

Flags: `--nodes`, `--density`, `--approaches {native,ean,leveled}`,
`--constraints {mono}` (monotonic only), `--validate`, `--out <csv>`.

Output: a per-approach **Speedup vs Native** table (one row per `density × N`,
columns per `k`), plus `build_ms`. Cell grammar: a **number** = speedup; `∞` = native
timed out while the transform succeeded; `qTO`/`bTO` = the transform's **query**/**build**
timed out (native was fine); `X+Y` = **both** failed (e.g. `qTO+TO`). Exact per-approach
status is in the matching `*_raw.csv`.

## Running E1 on Kùzu

Kùzu is embedded (no server). Only `GMARK_DIR` is needed — no Neo4j env vars.

```bash
pip install kuzu
export GMARK_DIR=$(pwd)/gmark

# one density at a time (results land in e1_kuzu.csv + e1_kuzu_raw.csv)
GMARK_DIR=$(pwd)/gmark python3 e1_breakeven_kuzu.py --density 1
GMARK_DIR=$(pwd)/gmark python3 e1_breakeven_kuzu.py --density 5 --validate
```

Same flags as the Neo4j runner (`--nodes`, `--density`, `--approaches`,
`--constraints`, `--validate`, `--out`). Output CSV format is byte-identical to
the Neo4j runner so both drop into `results/` and the dashboard.

Engine-specific notes (all handled automatically by the script): Kùzu has **no
Quantified Path Patterns**, so EAN is explicitly unrolled and only expressible
for `k ≤ 8`; recursion is capped at 30 hops, so longer `k` is reached by chaining
`TRAIL` segments; status tokens (`qTO`/`bTO`/`∞`/`X+Y`) match the Neo4j encoding;
the Leveled build is bounded by `BUILD_BUDGET` (1800 s, same as Neo4j) so a
pathological transform records `bTO` instead of hanging.

## Running E2

E2 needs no gMark — it downloads the SNAP Bitcoin datasets on first run (cached
under `$BITCOIN_CACHE`, default a temp dir) and parses the edge rating as the amount.
Only the Neo4j env vars are required.

```bash
export NEO4J_URI=bolt://localhost:7687 NEO4J_USER=neo4j NEO4J_PASS=*** NEO4J_DB=neo4j

# both datasets, all approaches, Q_mono
python3 e2_realworld_neo4j.py

# just Bitcoin Alpha, Native + Leveled, validate counts against the DP oracle
python3 e2_realworld_neo4j.py --datasets alpha --approaches native leveled --validate
```

Flags: `--datasets {alpha,otc}`, `--approaches {native,ean,leveled}`,
`--constraints {mono}`, `--validate`, `--out-dir <dir>`.

Output: one speedup table + one `_raw.csv` **per dataset** —
`results/e2_neo4j_{alpha,otc}.csv` (+ `..._raw.csv`) — same columns and status
tokens as E1 (`∞` / `T.O.` / `X+Y`), with `nodes`/`edges` in place of `density`/`N`.
Because real ratings are negative-inclusive, the Leveled start-sentinel sits at
`level = -100` (below any rating), not E1's `-1`.

## Correctness

Every query is gated against a local **DP ground-truth oracle** and cross-checked
so all three approaches return identical counts before any timing is reported.
(Note: Neo4j variable-length / quantified patterns use **trail semantics** — no
repeated relationship — which all three approaches honor consistently.)

## Implementation notes

- **Early-stop (skip) logic:** when two *consecutive* bounded path lengths `k`
  both time out (60s), all remaining longer bounded `k` are marked as timeout
  without running them — their generate-then-filter cost only grows with `k`. The
  unbounded query is always measured (never skipped); the skip is tracked
  independently per approach, and skipped cells are logged as `extrapolated-T.O.`
- **Leveled graph build:** a *general, per-constraint* graph — **not** optimized
  per query length `k`. One Leveled graph is materialized for the constraint (the
  `LIFT`-edge rule encodes the operator, e.g. `<` for `Q_mono`) and reused across
  all path lengths. A different constraint needs its own build. The build itself
  is implementation-optimized: stage nodes + deduplicated `LIFT` edges are computed
  in Python and bulk-`CREATE`d against an indexed key (~26× faster than the naive
  per-edge `MERGE`, verified to give identical counts).

## Notes / known limits

- Native and EAN's `count(p)` can exhaust the Neo4j server heap at large `N`
  (generate-then-filter / path enumeration). These show up as timeouts/OOM —
  which is itself the result the experiments are meant to demonstrate.
- The Leveled build is computed in Python and bulk-loaded (≈26× faster than the
  naive per-edge `MERGE`), verified to produce identical query counts.
