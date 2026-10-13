#!/usr/bin/env bash
# Download LDBC SNB Interactive v1 (Datagen v1.0.0) CsvComposite datasets
# from the LDBC Cloudflare mirror. Each archive is extracted into its own
# directory under data/.
#
# The SURF repository (repository.surfsara.nl) is NOT used: as of Oct 2026
# its TLS certificate is expired and served without its intermediate.
set -u
BASE="https://datasets.ldbcouncil.org/snb-interactive-v1"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA="$ROOT/data"
mkdir -p "$DATA"

for SF in "$@"; do
  name="social_network-sf${SF}-CsvComposite-LongDateFormatter.tar.zst"
  dst="$DATA/sf${SF}"
  if [ -d "$dst/extracted" ]; then echo "sf${SF}: already extracted"; continue; fi
  mkdir -p "$dst"
  echo "sf${SF}: downloading"
  for attempt in 1 2 3 4 5; do
    curl -L --http1.1 -C - --retry 5 --retry-delay 10 --connect-timeout 60 \
         -o "$dst/$name" "$BASE/$name" && break
    echo "sf${SF}: attempt $attempt failed, retrying"
    sleep 15
  done
  echo "sf${SF}: extracting"
  mkdir -p "$dst/extracted"
  tar --use-compress-program=unzstd -xf "$dst/$name" -C "$dst/extracted" || { echo "sf${SF}: EXTRACT FAILED"; continue; }
  rm -f "$dst/$name"
  echo "sf${SF}: done"
done
