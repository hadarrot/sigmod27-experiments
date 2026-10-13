#!/usr/bin/env bash
# Recreate the exact Neo4j used for E1, E2 and E3.
#
# The install is a tool, not project data, so it does not live in the paper
# repo. This script rebuilds it from scratch, which is why the 5 GB install
# can be deleted whenever the disk is needed.
#
#   ./e3/setup_neo4j.sh [install-dir]      default: ~/tools
set -eu
VER=2025.10.1
DEST="${1:-$HOME/tools}"
HOME_DIR="$DEST/neo4j-enterprise-$VER"

if [ -d "$HOME_DIR" ]; then
  echo "already installed at $HOME_DIR"
else
  mkdir -p "$DEST"
  echo "downloading Neo4j $VER Enterprise"
  curl -L --http1.1 -C - --retry 5 --retry-delay 10 \
       -o "$DEST/neo4j-enterprise-$VER-unix.tar.gz" \
       "https://dist.neo4j.org/neo4j-enterprise-$VER-unix.tar.gz"
  tar xzf "$DEST/neo4j-enterprise-$VER-unix.tar.gz" -C "$DEST"
  rm -f "$DEST/neo4j-enterprise-$VER-unix.tar.gz"

  # the configuration the papers report
  cat >> "$HOME_DIR/conf/neo4j.conf" <<'CONF'

# === E1/E2/E3 configuration ===
server.memory.heap.initial_size=4g
server.memory.heap.max_size=4g
server.memory.pagecache.size=4g
dbms.security.auth_enabled=false
CONF
fi

export JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@21}"
"$HOME_DIR/bin/neo4j-admin" server license --accept-evaluation
echo
echo "installed at $HOME_DIR"
echo "start with:  JAVA_HOME=$JAVA_HOME $HOME_DIR/bin/neo4j start"
echo
echo "Note: the evaluation licence is time limited. Accepted here for academic"
echo "use, which is what these experiments are."
