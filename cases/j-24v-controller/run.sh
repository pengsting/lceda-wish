#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p out
python ../../skill/scripts/gen.py --design design.json --report out/report.json "$@"
