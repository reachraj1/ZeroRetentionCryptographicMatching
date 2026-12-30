#!/usr/bin/env bash
# Run once on the server (Ubuntu 24.04). Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/.."
SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo

echo "1 of 2: system packages"
export DEBIAN_FRONTEND=noninteractive
$SUDO apt-get update -q
$SUDO apt-get install -y -q python3-venv

echo "2 of 2: Python packages"
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
echo "Installed. Next: copy network.json and secrets/hub.json here, then run scripts/server.sh start"
