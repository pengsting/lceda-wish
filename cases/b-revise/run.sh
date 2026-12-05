#!/usr/bin/env bash
# 案例 B：增量改版
# 基线一路 LED -> 追加第二路，原有部分必须逐项不变
set -u
cd "$(dirname "$0")"

python ../../skill/scripts/revise.py \
  --base base.json \
  --revise revise.json \
  --out out "$@"
