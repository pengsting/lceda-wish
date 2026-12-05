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

# 本地模型配置：demo/model.env（已 gitignore）。已存在的环境变量优先，不覆盖。
load_env() {
  [ -f "$1" ] || return 0
  while IFS='=' read -r k v; do
    [ -z "$k" ] && continue
    case "$k" in \#*) continue ;; esac
    v=${v%$'\r'}
    eval "cur=\${$k-}"
    [ -n "$cur" ] || export "$k=$v"
  done < "$1"
}
load_env ../../demo/model.env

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
  echo "  模型: $MODEL   接口: ${OPENAI_BASE_URL:-默认}"

  # 3a. 先探测：验证 endpoint 可达、密钥有效、模型名存在。不消耗 token。
  if $PY "$NL" --probe --model "$MODEL" -o out/design.json > out/probe.log 2>&1; then
    ok "接口可达，密钥有效（模型清单见 out/model-probe.json）"
    PROBED=1
  else
    bad "接口不可达或密钥无效：$(tail -1 out/probe.log)"
    PROBED=0
  fi

  # 3b. 真翻译。余额不足（402）与代码故障要分开报，不能混成一个 FAIL。
  if [ "$PROBED" -eq 1 ]; then
    $PY - "$MODEL" <<'PY'
import json, os, subprocess, sys
model = sys.argv[1]
prompts = json.load(open("prompts.json", encoding="utf-8"))["prompts"]
records, fail, billing = [], 0, 0
for p in prompts:
    out = os.path.join("out", f"design.{p['id']}.json")
    r = subprocess.run([sys.executable, "../../skill/scripts/nl2design.py",
                        "--prompt", p["text"], "-o", out],
                       capture_output=True, text=True)
    rec = {"id": p["id"], "prompt": p["text"], "ok": r.returncode == 0,
           "stderr": (r.stderr or "")[-600:]}
    if r.returncode != 0:
        if "402" in (r.stderr or ""):
            billing += 1
            print(f"  [SKIP] {p['id']}: 账户余额不足（402），接口与密钥已实测，翻译未执行")
        else:
            fail += 1
            print(f"  [FAIL] {p['id']}: 翻译未通过")
    else:
        d = json.load(open(out, encoding="utf-8"))
        e = p["expect"]
        comps = d.get("components", [])
        wires = d.get("wires", [])
        net_pins, pin_net = {}, {}
        cross = []
        for w in wires:
            for pin in w.get("pins", []):
                if pin in pin_net and pin_net[pin] != w["net"]:
                    cross.append(pin)
                pin_net[pin] = w["net"]
                net_pins.setdefault(w["net"], set()).add(pin)
        used = {pin.split(".")[0] for pin in pin_net}
        isolated = [c["designator"] for c in comps if c["designator"] not in used]
        missing = [x for x in e.get("mustInclude", []) if x not in {c["designator"] for c in comps}]
        thin = [n for n, ps in net_pins.items() if len(ps) < 2]

        # 只查结构与连通性：器件数、网络数、每个器件都接上、每个网至少两脚、没有引脚跨网。
        # 网络名叫什么不查——契约允许模型自由取名，查名字等于用一个模型的口径去判另一个模型。
        if len(comps) < e["minComponents"]:
            fail += 1
            print(f"  [FAIL] {p['id']}: 器件 {len(comps)} 少于预期 {e['minComponents']}")
        elif len(net_pins) < e["minNets"]:
            fail += 1
            print(f"  [FAIL] {p['id']}: 网络 {len(net_pins)} 少于预期 {e['minNets']}")
        elif missing:
            fail += 1
            print(f"  [FAIL] {p['id']}: 缺器件 {', '.join(missing)}")
        elif isolated:
            fail += 1
            print(f"  [FAIL] {p['id']}: 这些器件没接任何线 {', '.join(isolated)}")
        elif cross:
            fail += 1
            print(f"  [FAIL] {p['id']}: 这些引脚跨了两个网络 {', '.join(sorted(set(cross)))}")
        elif thin:
            fail += 1
            print(f"  [FAIL] {p['id']}: 这些网络不足两脚 {', '.join(thin)}")
        else:
            print(f"  [PASS] {p['id']}: {len(comps)} 器件 / {len(net_pins)} 网络 / "
                  f"全接、无跨网 / 已过契约校验")
        rec["components"] = len(comps)
        rec["nets"] = sorted(net_pins)
    records.append(rec)

outcome = "ok" if fail == 0 and billing == 0 else ("billing" if fail == 0 else "fail")
json.dump({"model": model, "outcome": outcome, "records": records},
          open(os.path.join("out", "model-run.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print(f"  运行记录: out/model-run.json（模型 {model}，结论 {outcome}）")
if fail:
    sys.exit(1)
sys.exit(0 if billing == 0 else 2)
PY
    RC=$?
    if [ "$RC" -eq 0 ]; then
      ok "三条需求翻译并通过校验，模型 $MODEL"
    elif [ "$RC" -eq 2 ]; then
      echo "  [SKIP] 接口与密钥已实测通过；账户余额不足，翻译未执行（不算失败，也不算通过）"
      echo "         充值后可重跑本案例，结论会自动变成 PASS"
    else
      bad "存在翻译失败，详见 out/model-run.json"
    fi
  fi
fi

hr
if [ "$FAIL" -eq 0 ]; then
  echo "=== 判定: PASS ==="
  exit 0
else
  echo "=== 判定: FAIL（$FAIL 项） ==="
  exit 1
fi
