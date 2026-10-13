# E3 - LDBC SNB Interactive v1 (revision experiment)

Added for the SIGMOD'27 revision, answering R2.O3 and R4.O3.

**These files are the single source of truth for E3.** The paper's Table 5,
its figure and the dashboard are all generated from or checked against them.

## Provenance

Measured on 2026-10-13 by `e3/run_e3.sh 0.1 0.3 1 3 10 30`, which runs one
scale factor at a time and commits after each. An earlier run of the same
experiment wrote its CSVs to a temporary directory and lost them; this run
writes here.

Harness: the unchanged E2 harness. `e3_snb_neo4j.py` contains no measurement
code of its own, it imports `e2_realworld_neo4j.py` and swaps only the graph
source, so builds, queries, timeouts, trimmed means and CSV emission are the
same code path E2 uses.

Graph: the LDBC SNB `person_knows_person` subgraph, Datagen v1.0.0,
CsvComposite-LongDateFormatter, with `creationDate` as the ordered edge value.
Fetched by `e3/download_snb.sh` from the LDBC Cloudflare mirror
(`datasets.ldbcouncil.org`). The SURF repository is not used: as of Oct 2026
its TLS certificate is expired and served without its intermediate.

Environment: MacBook Air (Mac16,13, 10 cores, 16 GB), Neo4j 2025.10.1
Enterprise, 4 GB heap, 4 GB page cache, under `caffeinate`. Same configuration
as E1 and E2.

Budgets: 60 s query cap, 1,800 s build budget, 10 cold runs, trimmed mean.

Sleep: `e3/sleep_watch.py` ran for the whole sweep and recorded **zero**
sleeps. It compares wall clock against the monotonic clock, which is suspended
during sleep on macOS, so any drift between them is sleep time. Counting
`pmset -g log` entries is not reliable for this: that log is a rolling buffer
and its count can decrease during a run.

## Files

- `e3_snb_sf<SF>.csv` - speedup over Native (build + query) per path length.
  `∞` = Native timed out and the transform answered. `qTO+TO` = both timed out.
  `bTO` = the transform's build exceeded the budget. `bOOM` = the build ran out
  of memory.
- `e3_snb_sf<SF>_raw.csv` - per-k latencies: build ms, trimmed mean, median,
  result count, status, and all 10 individual run times. The figure is built
  from these.
- `e3_snb_validation.csv` - distinct (s,t) pair counts and which approaches
  agree. Every count matches the first run exactly.
- `e3_snb_sf100_sf300.csv` - SF100 and SF300, **not** re-run. They were
  measured once and not repeated, because re-confirming that no approach builds
  would cost 97 GB of downloads. Kept separate so the provenance is explicit.

## Correctness

The harness `--validate` DP oracle assumes a small value domain (Bitcoin has
~20 distinct ratings) and does not terminate on near-distinct timestamps, so
correctness was checked against two independently written oracles, one
set-based and one packing pairs into int64 codes with numpy. Native, EAN and
Leveled agree with each other wherever more than one of them completes.
