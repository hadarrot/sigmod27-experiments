#!/usr/bin/env bash
# Run E3 one scale factor at a time, committing results after each so a
# crash or a killed session can never lose a completed scale factor again.
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export JAVA_HOME=/opt/homebrew/opt/openjdk@21
for SF in "$@"; do
  echo "=== $(date '+%F %T')  starting sf${SF} ==="
  caffeinate -dimsu python3 e3_snb_neo4j.py --scale-factors "$SF" 2>&1
  echo "=== $(date '+%F %T')  finished sf${SF} (exit $?) ==="
  git add -A results/ && git commit -q -m "E3: sf${SF} results (re-run)

Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>" && \
  git push -q origin HEAD && echo "pushed sf${SF}"
done
echo "=== $(date '+%F %T')  ALL DONE ==="
