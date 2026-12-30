#!/usr/bin/env bash
# Run once on each server (Ubuntu 24.04). Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."
COMMIT=d3afc08dbecf604de84ee1895c9cb8172c73666d
SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo

echo "1 of 3: system packages"
export DEBIAN_FRONTEND=noninteractive
$SUDO apt-get update -q
$SUDO apt-get install -y -q python3-venv git build-essential cmake automake libtool yasm openssl libssl-dev \
  libgmp-dev libsodium-dev libboost-dev libboost-thread-dev libboost-filesystem-dev libboost-iostreams-dev

echo "2 of 3: Python packages"
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt

echo "3 of 3: scoring toolkit (this is the slow part)"
if [ ! -x mp-spdz/semi-bin-party.x ]; then
  if [ ! -d mp-spdz/.git ]; then
    git init -q mp-spdz
    git -C mp-spdz remote add origin https://github.com/data61/MP-SPDZ
  fi
  git -C mp-spdz fetch -q --depth 1 origin "$COMMIT"
  git -C mp-spdz checkout -q "$COMMIT"
  MEMORY_GB=$(awk '/MemTotal/ {print int($2/1048576)}' /proc/meminfo)
  JOBS=$(( MEMORY_GB / 3 )); [ "$JOBS" -lt 1 ] && JOBS=1; [ "$JOBS" -gt "$(nproc)" ] && JOBS=$(nproc)
  make -C mp-spdz -j "$JOBS" semi-bin-party.x > mp-spdz-build.log 2>&1 || { tail -20 mp-spdz-build.log; exit 1; }
fi
echo "Installed. Next: copy network.json and this server's key file here, then run scripts/server.sh start hub (or operator)"
