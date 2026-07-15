# Results

Raw outputs of the experiment runs — this is the data the paper reports. The same suite re-run
on a larger machine lives in `../cluster_results/`.

Each run has a `.csv` (the speedup table) and a `..._raw.csv` (per-cell build/query times +
counts); some runs also include a `.log` (full console output: builds, skips, the printed
tables).

Runs present here: `e1_{neo4j,kuzu}_density{1,5,10}` (E1) and `e2_neo4j_{alpha,otc}` (E2).
The per-run notes below document the density-1 Neo4j run in full; the others follow the same
recipe with `--density` / `--datasets` changed.

## How to read the CSV

Columns: `query, density, nodes, approach, build_ms, <one column per k>, unbounded`.

- Each `k` cell is the **Speedup vs Native** = `Latency_native / (Build + Query)` for
  that approach. `> 1` means the transform (including its build cost) is faster than
  native; `< 1` means native still wins at that `k`.
- `∞` = **native timed out** (>60s) while the transform succeeded — the transform is
  effectively infinitely faster there.
- `qTO` / `bTO` = the **transform itself** timed out — its **query** (`qTO`) or its
  **build** (`bTO`) exceeded the cap, while native was fine.
- `X+Y` = **both** failed (e.g. `qTO+TO` = transform query T.O. *and* native T.O.).
- `build_ms` = build time of the transform (seconds × 1000). Native pays no build
  (it queries the input graph directly).
- Only `ean` and `leveled` rows appear: native is the baseline (denominator), so its
  own speedup is 1 by definition.

Reproduce semantics, runs, and timeouts: see the top-level `README.md`.

---

## Runs

### `e1_neo4j_density1.{csv,log}` + `e1_neo4j_density1_raw.csv` — E1, Neo4j, density = 1

- **Engine:** Neo4j 2025.10.1, Enterprise, 4 G heap / 4 G page cache (all three matter —
  see the top-level `README.md`).
- **Query:** `Q_mono` (strictly increasing edge amounts, `<`).
- **Approaches:** Native (baseline), EAN, Leveled.
- **Graph:** gMark synthetic, density `D = 1` (E ≈ N edges), sizes
  `N ∈ {100, 1000, 10000, 100000, 1000000}`.
- **Path lengths:** `k ∈ {2,4,8,…,1024, unbounded}`.
- **Measurement:** 10 runs per query, **trimmed mean** (drop fastest + slowest);
  median + per-cell raw runtimes kept in `e1_neo4j_density1_raw.csv`.
- **How produced:**
  ```bash
  export NEO4J_URI=bolt://localhost:7687 NEO4J_USER=neo4j NEO4J_PASS=*** NEO4J_DB=*** GMARK_DIR=/path/to/gmark
  python3 e1_breakeven_neo4j.py --nodes 100 1000 10000 100000 1000000 \
          --density 1.0 --approaches native ean leveled --constraints mono \
          --out results/e1_neo4j_density1.csv
  ```
- **`...csv`** = speedup-vs-native table (one row per approach × N; `∞` = native T.O.).
  **`..._raw.csv`** = per (approach, k): `build_ms`, `query_trimmed_mean_ms`,
  `query_median_ms`, `count`, `status`, and `runs_ms` (all 10 individual run times, ms,
  `;`-separated, for future re-analysis) — so the transforms keep their runtime even at
  the `∞` cells (e.g. at N = 100k the Leveled query is ~75–79 ms flat across *all* k,
  including unbounded).
- **Headline:** Native breaks earlier the larger the graph — times out past `k = 512`
  at N = 10k, `k = 256` at N = 100k, `k = 128` at N = 1M, and can't answer unbounded
  for N ≥ 10k. Transforms stay feasible throughout and win (`∞`) at every k where Native
  dies; break-even (speedup > 1) lands around `k = 128–256` at mid-to-large N, reaching
  ~80× on unbounded at N = 1000. At N = 1M the builds are real (Native load 23.6 s,
  EAN 27.9 s, Leveled 58.6 s), so those speedups fold in a genuine build cost.
- **Notes:** early-stop fired at N = 100k and 1M (Native skipped trailing k after two
  consecutive timeouts; see `.log`); transient defunct-connection errors at 100k/1M were
  caught and the run recovered.
