#!/usr/bin/env bash
# 案例 G：STM32F103RCT6 最小系统，零折点全自动（贴脚摆放 + 电源符号 + 正交布线）
set -e
cd "$(dirname "$0")"
python ../../skill/scripts/design_check.py design.json
python ../../skill/scripts/gen.py --design design.json \
  --report out/report.json --ledger out/ledger.json "$@"
