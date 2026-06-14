# Results

Raw outputs of the experiment runs. Each run has a `.csv` (the speedup table) and a
`.log` (full console output: builds, skips, the printed tables).

## How to read the CSV

Columns: `query, density, nodes, approach, build_ms, <one column per k>, unbounded`.

- Each `k` cell is the **Speedup vs Native** = `Latency_native / (Build + Query)` for
  that approach. `> 1` means the transform (including its build cost) is faster than
  native; `< 1` means native still wins at that `k`.
- `∞` = **native timed out** (>60s) while the transform succeeded — the transform is
  effectively infinitely faster there.
- `T.O.` = the **transform itself** timed out.
- `build_ms` = build time of the transform (seconds × 1000). Native pays no build
  (it queries the input graph directly).
- Only `ean` and `leveled` rows appear: native is the baseline (denominator), so its
  own speedup is 1 by definition.

Reproduce semantics, runs, and timeouts: see the top-level `README.md`.

---

## Runs

### `e1_neo4j_density1.{csv,log}` — E1, Neo4j, density = 1

- **Engine:** Neo4j 5.x.
- **Query:** `Q_mono` (strictly increasing edge amounts, `<`).
- **Approaches:** Native (baseline), EAN, Leveled.
- **Graph:** gMark synthetic, density `D = 1` (E ≈ N edges), sizes
  `N ∈ {100, 1000, 10000, 100000}`. (N = 10⁶ deferred — needs bulk import; Native
  OOM-crashed the server at that scale.)
- **Path lengths:** `k ∈ {2,4,8,…,1024, unbounded}`.
- **How produced:**
  ```bash
  export NEO4J_URI=bolt://localhost:7687 NEO4J_USER=neo4j NEO4J_PASS=*** NEO4J_DB=*** GMARK_DIR=/path/to/gmark
  python3 e1_breakeven_neo4j.py --nodes 100 1000 10000 100000 \
          --density 1.0 --approaches native ean leveled --constraints mono \
          --out results/e1_neo4j_density1.csv
  ```
- **Headline:** transforms cross break-even (speedup > 1) around `k = 128` at large
  `N`; native times out (`∞`) past `k = 256` at N = 10k and past `k = 128` at N = 100k;
  both transforms reach ~100–136× on the unbounded query at N = 1000. EAN and Leveled
  track closely (Leveled query slightly faster, EAN cheaper to build).
- **Notes:** the early-stop fired at N = 100000 (Native skipped `k = 1024` after two
  consecutive timeouts; logged in the `.log`). One transient defunct-connection error
  appeared at N = 100000 but the run recovered and completed.

### `e1_neo4j_density1_N1e6.{csv,log}` — E1, Neo4j, density = 1, N = 10⁶

Same setup as above, for the single largest size **N = 1,000,000** (run separately
because the load is slow at this scale). Builds are real here (Native 27.5s, EAN 29.8s,
Leveled 55.7s — at 1M the graph load is no longer instant). **Native times out from
k = 128 onward**, so both transforms win (`∞`) for every k ≥ 128 including unbounded;
below that Native's no-build edge keeps speedup < 1. Confirms the trend: the larger the
graph, the earlier Native breaks. Command identical to above with `--nodes 1000000`.
