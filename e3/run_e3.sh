#!/usr/bin/env bash
# Run E3 one scale factor at a time, committing after each so a crash or a
# killed session cannot lose a completed scale factor.
#
# SLEEP: a system sleep mid-run invalidates every timing it spans, and
# `caffeinate -s` only holds on AC power - on 2026-10-13 the machine slept
# repeatedly on battery while caffeinate -i was held, which is what made the
# first sf3 run unusable. So rather than trusting any assertion, we read the
# power log before and after each scale factor and DISCARD the result if the
# machine actually slept while it was being measured.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export JAVA_HOME=/opt/homebrew/opt/openjdk@21

# count real Sleep entries in the power log (not assertions, not DarkWake)
sleep_count() { pmset -g log 2>/dev/null | grep -c "Entering Sleep state"; }

for SF in "$@"; do
  echo "=== $(date '+%F %T')  starting sf${SF} ==="
  pmset -g batt | head -1
  before=$(sleep_count)

  caffeinate -dimsu python3 e3_snb_neo4j.py --scale-factors "$SF" 2>&1
  rc=$?

  after=$(sleep_count)
  slept=$(( after - before ))
  if [ "$slept" -gt 0 ]; then
    echo "=== $(date '+%F %T')  sf${SF} DISCARDED: machine slept ${slept} time(s) during the run ==="
    rm -f "results/e3_snb_sf${SF}.csv" "results/e3_snb_sf${SF}_raw.csv"
    echo "Re-run sf${SF} with the machine on AC power."
    continue
  fi

  echo "=== $(date '+%F %T')  finished sf${SF} (exit $rc, no sleep) ==="
  git add -A results/ && git commit -q -m "E3: sf${SF} results (re-run)

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>" && \
  git push -q origin HEAD && echo "pushed sf${SF}"
done
echo "=== $(date '+%F %T')  ALL DONE ==="
