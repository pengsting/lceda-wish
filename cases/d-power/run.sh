#!/usr/bin/env bash
# 案例 D：5V 转 3.3V 电源板
# 多器件（LDO + 输入输出电容 + 指示灯）、多网络、导线绕开中间引脚
set -u
cd "$(dirname "$0")"

python ../../skill/scripts/gen.py \
  --design design.json \
  --ledger out/ledger.json \
  --report out/report.json "$@"
