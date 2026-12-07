#!/usr/bin/env bash
# 不给工程名时，先生成本案例专用的 LED 基线。
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
SCRIPTS="$ROOT/skill/scripts"
OUT="$HERE/out"
mkdir -p "$OUT"

PROJ="${1:-}"
if [ -z "$PROJ" ]; then
  PROJ="preston-case-h-led-indicator"
  python "$ROOT/skill/scripts/gen.py" --design "$ROOT/cases/a-coldstart/design.json" \
    --prefix preston-case-h --report "$OUT/baseline.json" || exit $?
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
  --zoom 270,180,350,320 --zoom-out "$OUT/zoom_right.png"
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
