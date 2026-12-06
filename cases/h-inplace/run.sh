#!/usr/bin/env bash
# 案例 H：在已有工程上原地改图（不新建工程）
#
# 用法:
#   bash run.sh <已有工程名>        # 例如 preston-stm32f103rct6-minsys-auto-34
#   bash run.sh                     # 不给参数时，自动取最新的 preston-stm32f103rct6-minsys-auto-*
#
# 做三件事：① 只读快照（顺带出整图）② 按 fix.json 原地改 ③ 判定 + 出改后整图与局部放大
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
SCRIPTS="$ROOT/skill/scripts"
OUT="$HERE/out"
mkdir -p "$OUT"

PROJ="${1:-}"
if [ -z "$PROJ" ]; then
  PROJ="$(ls -1dt "$HOME/Documents/LCEDA-Pro/projects"/preston-stm32f103rct6-minsys-auto* 2>/dev/null | head -1 | xargs -r basename)"
fi
if [ -z "$PROJ" ]; then
  echo "找不到可测工程：先生成一块板（python skill/scripts/gen.py --design <design.json>）"
  exit 2
fi

echo "被测工程: $PROJ"
echo

echo "=== 1/3 只读快照 ==="
python "$SCRIPTS/revise_inplace.py" --name "$PROJ" --list \
  --render "$OUT/before.png" --report "$OUT/snapshot.json" || exit 3

echo
echo "=== 2/3 原地改（按 fix.json） ==="
python "$SCRIPTS/revise_inplace.py" --name "$PROJ" --patch "$HERE/fix.json" \
  --render "$OUT/after.png" --report "$OUT/report.json" \
  --zoom 690,430,810,510 --zoom-out "$OUT/zoom_right.png"
CODE=$?

echo
echo "=== 3/3 产物 ==="
for f in before.png after.png zoom_right.png snapshot.json report.json; do
  [ -f "$OUT/$f" ] && echo "  $OUT/$f"
done

echo
if [ $CODE -eq 0 ]; then
  echo "=== 案例 H 判定: PASS ==="
  echo "  同一工程内原地改，未点名区域零改动，网表未变，改动已落盘且重开后仍生效"
else
  echo "=== 案例 H 判定: FAIL (exit $CODE) ==="
fi
exit $CODE
