#!/usr/bin/env bash
# 案例 F：STM32F103RCT6 最小系统（主控级器件）
#
# 验的不是「画完就好」，而是四个数字：耗时、DRC 条数与类型、布线成功率、失败点。
# 引脚号全部来自库符号真实定义（不是按 LQFP64 顺序猜的），布局按引脚坐标就近排。
set -u
cd "$(dirname "$0")"

python ../../skill/scripts/design_check.py design.json | tail -6
echo "--- 开始生成 ---"
# --into auto：有同名工程就改它，不新建（见 skill/SKILL.md「工程命名」）
time python ../../skill/scripts/gen.py --design design.json --into auto --report out/report.json
