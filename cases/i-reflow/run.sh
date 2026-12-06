#!/usr/bin/env bash
# 案例 I：在同一个工程里只重画一小块（不新建工程、不碰块外）
#
# 用法:
#   bash run.sh                      # 默认拿最新的 preston-stm32f103rct6-minsys-auto* 工程，重画 C3
#   bash run.sh <工程名> C3,R1        # 指定工程与位号
#
# 做三件事：① 局部重画 ② 逐图元比对块外是否零改动 ③ 出改前/改后同区域图
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="$HERE/out"
mkdir -p "$OUT"

PROJ="${1:-latest}"
REDRAW="${2:-C3}"

echo "被测工程: $PROJ   重画: $REDRAW"
echo

python "$ROOT/skill/scripts/reflow.py" \
  --design "$ROOT/cases/g-mcu-auto/design.json" \
  --into "$PROJ" --redraw "$REDRAW" \
  --out-dir "$OUT"

CODE=$?

echo
for f in before.png after.png page.png reflow_report.json; do
  [ -f "$OUT/$f" ] && echo "  $OUT/$f"
done

exit $CODE
