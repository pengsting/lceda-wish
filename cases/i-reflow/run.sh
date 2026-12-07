#!/usr/bin/env bash
# 不给工程名时，先生成本案例专用的 LED 基线。
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="$HERE/out"
mkdir -p "$OUT"

PROJ="${1:-}"
if [ -z "$PROJ" ]; then
  PROJ="preston-case-i-led-indicator"
  python "$ROOT/skill/scripts/gen.py" --design "$ROOT/cases/a-coldstart/design.json" \
    --prefix preston-case-i --report "$OUT/baseline.json" || exit $?
fi

REDRAW="${2:-R1}"
if [ "$#" -ge 2 ]; then shift 2; else set --; fi

echo "被测工程: $PROJ   重画: $REDRAW"
echo

python "$ROOT/skill/scripts/reflow.py" \
  --design "$ROOT/cases/a-coldstart/design.json" \
  --into "$PROJ" --redraw "$REDRAW" \
  --out-dir "$OUT" "$@"

CODE=$?

echo
for f in before.png after.png page.png reflow_report.json; do
  [ -f "$OUT/$f" ] && echo "  $OUT/$f"
done

exit $CODE
