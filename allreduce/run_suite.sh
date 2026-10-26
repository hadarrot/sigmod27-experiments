#!/usr/bin/env bash
# Full allReduce suite (E1 grid, then the real graphs), then the plan profiles.
# Needs the same Neo4j server as E1/E2 (see README). Keep the machine awake.
set -eu
cd "$(dirname "$0")"
OUT=../results/allreduce
mkdir -p "$OUT"
for D in 1 5 10; do
  AR_SUITE=e1 python3 run_allreduce.py --density $D --out "$OUT/e1_allreduce_density$D.csv"
done
AR_SUITE=e2 python3 run_allreduce.py --out "$OUT/e2_allreduce.csv"
python3 profile_plans.py
python3 profile_all.py
