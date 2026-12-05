#!/usr/bin/env bash
# 案例 E：自然语言入口
#
# 做三件事：
#   1. 三份真实需求单必须通过契约校验（证明契约不误杀）
#   2. 一份故意写坏的需求单必须被拒，且错误要指到具体位置（证明契约不虚设）
#   3. 配了模型接口时，把三条自然语言需求真的翻译一遍再校验（记录模型名与版本）
#
# 没配 OPENAI_API_KEY 时第 3 步自动跳过，前两步照常判定 —— 本案例不强制依赖模型。
set -u
cd "$(dirname "$0")"

PY=python
CHECK=../../skill/scripts/design_check.py
NL=../../skill/scripts/nl2design.py
FAIL=0

hr() { printf '%s\n' "------------------------------------------------------------"; }
ok() { printf '  [PASS] %s\n' "$1"; }
bad() { printf '  [FAIL] %s\n' "$1"; FAIL=$((FAIL + 1)); }

echo "=== 案例 E：自然语言入口契约自检 ==="
hr

echo "[1/3] 真实需求单应通过校验"
for f in ../a-coldstart/design.json ../d-power/design.json ../b-revise/revise.json; do
  if $PY "$CHECK" "$f" > /dev/null 2>&1; then
    ok "$(basename "$(dirname "$f")")/$(basename "$f")"
  else
    bad "$f 未通过校验（契约误杀了合法需求单）"
  fi
done
hr

echo "[2/3] 写坏的需求单必须被拒，且错误定位到具体位置"
OUT=$($PY "$CHECK" bad-design.json 2>&1)
CODE=$?
if [ "$CODE" -eq 0 ]; then
  bad "坏需求单被判为可生成（契约形同虚设）"
else
  N=$(printf '%s\n' "$OUT" | grep -c '^  - ')
  if [ "$N" -ge 5 ]; then
    ok "已拒绝，报出 $N 处具体错误（重复位号 / 编号格式 / 坐标类型 / 不存在位号 / pins 数量 / via 格式 / 警告缺理由）"
  else
    bad "只报出 $N 处错误，少于预期，错误定位不够具体"
  fi
fi
hr

echo "[3/3] 自然语言翻译（需要 OPENAI_API_KEY，未配置则跳过）"
if [ -z "${OPENAI_API_KEY:-}" ]; then
  echo "  [SKIP] 未配置 OPENAI_API_KEY，跳过真实调用"
  echo "         契约部分已通过；模型部分用下面的命令补测："
  echo "           set OPENAI_API_KEY=sk-xxx"
  echo "           python $NL --prompt \"<prompts.json 里的 text>\" -o out/design.json"
  echo "         或只生成提示词交给任意 Agent：加 --print-prompt"
else
  MODEL="${OPENAI_MODEL:-gpt-4o-mini}"
  $PY - "$MODEL" <<'PY'
import json, os, subprocess, sys
model = sys.argv[1]
prompts = json.load(open("prompts.json", encoding="utf-8"))["prompts"]
records, fail = [], 0
for p in prompts:
    out = os.path.join("out", f"design.{p['id']}.json")
    r = subprocess.run([sys.executable, "../../skill/scripts/nl2design.py",
                        "--prompt", p["text"], "-o", out],
                       capture_output=True, text=True)
    rec = {"id": p["id"], "prompt": p["text"], "ok": r.returncode == 0,
           "stderr": (r.stderr or "")[-600:]}
    if r.returncode != 0:
        fail += 1
        print(f"  [FAIL] {p['id']}: 翻译未通过")
    else:
        d = json.load(open(out, encoding="utf-8"))
        e = p["expect"]
        nets = {w["net"] for w in d.get("wires", [])}
        miss = [n for n in e["mustHaveNets"] if n not in nets]
        comps = len(d.get("components", []))
        if comps < e["minComponents"]:
            fail += 1
            print(f"  [FAIL] {p['id']}: 器件 {comps} 少于预期 {e['minComponents']}")
        elif miss:
            fail += 1
            print(f"  [FAIL] {p['id']}: 缺网络 {', '.join(miss)}")
        else:
            print(f"  [PASS] {p['id']}: {comps} 器件 / {len(nets)} 网络 / 已通过契约校验")
        rec["components"] = comps
        rec["nets"] = sorted(nets)
    records.append(rec)
json.dump({"model": model, "records": records},
          open(os.path.join("out", "model-run.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print(f"  模型 {model} 的运行记录已写入 out/model-run.json")
sys.exit(1 if fail else 0)
PY
  if [ $? -eq 0 ]; then ok "三条需求翻译并通过校验，模型 $MODEL"; else bad "存在翻译失败，详见 out/model-run.json"; fi
fi

hr
if [ "$FAIL" -eq 0 ]; then
  echo "=== 判定: PASS ==="
  exit 0
else
  echo "=== 判定: FAIL（$FAIL 项） ==="
  exit 1
fi
