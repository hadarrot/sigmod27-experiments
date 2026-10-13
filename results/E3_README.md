# E3 - LDBC SNB Interactive v1 (revision experiment)

Added for the SIGMOD'27 revision, answering R2.O3 and R4.O3.

Harness: the unchanged E2 harness (`e2_realworld_neo4j.py`) run on the
LDBC SNB `person_knows_person` subgraph, with `creationDate` as the
ordered edge value.

Environment: MacBook Air (Mac16,13, 10 cores, 16 GB), Neo4j 2025.10.1
Enterprise, 4 GB heap, 4 GB page cache, under `caffeinate`. Same
configuration as E1 and E2. Not re-run on Moriah.

Budgets: 60 s query cap, 1,800 s build budget, 10 cold runs, trimmed mean.

## Files

- `e3_snb_neo4j.csv` - build times and speedup over Native (build + query)
  per path length. `INF` = Native timed out and the transform answered.
  `TO` = both timed out. `bTO` = the transform's build exceeded the budget
  so no query ran. `bOOM` = the build ran out of memory.
- `e3_snb_validation.csv` - distinct (s,t) pair counts, checked against two
  independently written oracles (one set-based, one packing pairs into
  int64 codes with numpy). The harness `--validate` DP oracle assumes a
  small value domain and does not terminate on near-distinct timestamps.

## Provenance warning

The per-k raw latency measurements for E3 were written to a temporary
directory instead of this one and were lost. The tables above were
recovered from the dashboard, which is the complete record of what was
reported. Reproducing the raw latencies requires re-running E3.
