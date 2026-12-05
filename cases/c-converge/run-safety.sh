#!/usr/bin/env bash
# 安全网自检：让收敛器每轮都发一个必定失败的动作
# 预期：同一规则连续 2 轮无改善 -> 止损，判定 FAIL，退出码 1
# 这不是业务案例，是给「不谎报通过」这条底线做的压力测试
set -u
cd "$(dirname "$0")"

python ../../skill/scripts/converge.py \
  --design design.json \
  --report out/report.safety.json \
  --chaos
