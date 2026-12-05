#!/usr/bin/env bash
# 案例 C：闭环收敛
# 初始图带一段悬空导线 -> 收敛器定位并修复 -> 重跑到 DRC 归零
set -u
cd "$(dirname "$0")"

python ../../skill/scripts/converge.py \
  --design design.json \
  --report out/report.json "$@"
