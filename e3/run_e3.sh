#!/usr/bin/env bash
# Run E3 one scale factor at a time, committing results after each so a
# crash or a killed session can never lose a completed scale factor again.
#
# POWER: `caffeinate -s` only prevents system sleep while on AC. On battery
# macOS sleeps anyway, which silently corrupts every timing in the run. So we
# refuse to start on battery, and abort a scale factor if the machine is
# unplugged mid-run rather than reporting numbers measured across a sleep.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export JAVA_HOME=/opt/homebrew/opt/openjdk@21

on_ac() { pmset -g batt | head -1 | grep -q "'AC Power'"; }

if ! on_ac; then
  echo "REFUSING TO START: running on battery. Plug the machine in first." >&2
  echo "caffeinate cannot prevent system sleep on battery, and a sleep mid-run" >&2
  echo "invalidates every timing it spans." >&2
  exit 1
fi

for SF in "$@"; do
  echo "=== $(date '+%F %T')  starting sf${SF} ==="
  # watchdog: kill the run if the machine leaves AC power
  ( while sleep 30; do
      on_ac || { echo "=== POWER LOST - aborting sf${SF}, results invalid ==="
                 pkill -f "e3_snb_neo4j.py --scale-factors ${SF}"; exit 0; }
    done ) & WATCH=$!

  caffeinate -dimsu python3 e3_snb_neo4j.py --scale-factors "$SF" 2>&1
  rc=$?
  kill "$WATCH" 2>/dev/null

  if ! on_ac; then
    echo "=== $(date '+%F %T')  sf${SF} DISCARDED: machine left AC power ==="
    rm -f "results/e3_snb_sf${SF}.csv" "results/e3_snb_sf${SF}_raw.csv"
    exit 1
  fi
  echo "=== $(date '+%F %T')  finished sf${SF} (exit $rc) ==="
  git add -A results/ && git commit -q -m "E3: sf${SF} results (re-run)

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>" && \
  git push -q origin HEAD && echo "pushed sf${SF}"
done
echo "=== $(date '+%F %T')  ALL DONE ==="
