#!/usr/bin/env bash
# Atalhos: ./run.sh cli | api | web | mcp | test
set -euo pipefail
cd "$(dirname "$0")"

# shellcheck disable=SC1091
if [ -f .venv/bin/activate ]; then
  source .venv/bin/activate
fi

case "${1:-web}" in
  cli)  python main.py -cli ;;
  api)  python -m api.server ;;
  web)  python main.py ;;
  mcp)  python -m mcps.server ;;
  test) python -m pytest tests/ -v ;;
  *)
    echo "Uso: ./run.sh {cli|api|web|mcp|test}" >&2
    exit 1
    ;;
esac
