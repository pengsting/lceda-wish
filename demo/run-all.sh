#!/usr/bin/env bash
# 依次跑完六个案例，汇总判定。案例 E 不依赖模型，无密钥也能判定通过。
# 用法: bash demo/run-all.sh
set -u
cd "$(dirname "$0")/.."

pass=0
fail=0
declare -a results

run_case() {
  local name="$1" dir="$2"
  echo ""
  echo "############################################################"
  echo "# $name"
  echo "############################################################"
  if ( cd "$dir" && bash run.sh ); then
    results+=("PASS  $name")
    pass=$((pass + 1))
  else
    results+=("FAIL  $name")
    fail=$((fail + 1))
  fi
}

run_case "案例 A：从零生成一路 LED 指示电路" cases/a-coldstart
run_case "案例 B：增量改版（锁定部分零改动）" cases/b-revise
run_case "案例 C：DRC 闭环收敛" cases/c-converge
run_case "案例 D：5V 转 3.3V 电源板（多器件多网络绕线）" cases/d-power
run_case "案例 E：自然语言入口契约（不依赖模型可复现）" cases/e-nl
run_case "案例 F：STM32F103RCT6 最小系统（64 脚 MCU）" cases/f-mcu

echo ""
echo "============================================================"
echo "汇总"
echo "============================================================"
for r in "${results[@]}"; do echo "  $r"; done
echo ""
echo "通过 $pass / 失败 $fail"

[ "$fail" -eq 0 ] || exit 1
