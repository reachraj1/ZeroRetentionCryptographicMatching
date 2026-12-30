#!/usr/bin/env bash
# scripts/server.sh start hub | start operator | stop | logs
cd "$(dirname "$0")/.."
running() { [ -f server.pid ] && kill -0 "$(cat server.pid)" 2>/dev/null; }
case "${1:-}" in
  start)
    [ "$2" = hub ] || [ "$2" = operator ] || { echo "Say which one: start hub, or start operator"; exit 1; }
    running && { echo "Already running. Use stop first."; exit 1; }
    nohup .venv/bin/python -m empmatch serve "$2" > server.log 2>&1 &
    echo $! > server.pid
    sleep 3
    if running; then echo "$2 is running"; else echo "It did not start:"; tail -20 server.log; exit 1; fi ;;
  stop) running && kill "$(cat server.pid)"; rm -f server.pid; echo "stopped" ;;
  logs) tail -n 50 -f server.log ;;
  *) echo "Use: scripts/server.sh start hub | start operator | stop | logs"; exit 1 ;;
esac
