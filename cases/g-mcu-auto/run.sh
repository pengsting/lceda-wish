#!/usr/bin/env bash
# 案例 G：STM32F103RCT6 最小系统，零折点全自动（贴脚摆放 + 电源符号 + 正交布线）
set -e
cd "$(dirname "$0")"
python ../../skill/scripts/design_check.py design.json
# --into auto：同名工程已经存在就改它（整页重画，工程/UUID 不变），没有才新建。
# 用例不再靠"又建一版"来跑通——那种做法会把工程堆成 auto-2…auto-42。
python ../../skill/scripts/gen.py --design design.json --into auto \
  --report out/report.json --ledger out/ledger.json
