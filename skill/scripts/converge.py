"""闭环收敛：故意带错的图 -> 按策略库修复 -> 重跑到 0 -> 同策略无效即止损。

用法:
    python converge.py --design ../../cases/c-converge/design.json --report out/report.json

设计要点（都是实测踩出来的）：
- 生成与修复必须在同一个会话里完成，跨会话改动不落盘（见 research-notes/2026-12-05-persist.md）
- DRC 布尔返回值不等于零错误，一律按 rules 逐条判定
- 同一策略连续两轮无效果即停止，不无限重试，也不谎报通过
"""

import argparse
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gen
import lceda_cli
import preflight

CONVERGE_TEMPLATE = os.path.join(HERE, "js", "converge.js.tmpl")
CREATE_TEMPLATE = os.path.join(HERE, "js", "create_project.js.tmpl")

MAX_ROUNDS = 5
STOP_LOSS_ROUNDS = 2

# 可自动修的规则：悬空导线 / 悬浮网络，处理方式都是删除该导线
WIRE_REMOVAL_RULES = ("SHOWDANDLING", "SHOWFLOATING")


def render(template_path, design, phase=None):
    with open(template_path, encoding="utf-8") as f:
        tpl = f.read()
    tpl = tpl.replace("__DESIGN_JSON__", json.dumps(design, ensure_ascii=False))
    if phase is not None:
        tpl = tpl.replace("__PHASE__", phase)
    return tpl


def invoke_js(session, source, timeout=600):
    fd, path = tempfile.mkstemp(suffix=".js", prefix="conv_")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(source)
        return lceda_cli.invoke(session, path, timeout=timeout)
    finally:
        os.unlink(path)


def rule_of(item):
    return (item.get("rule") or item.get("name") or "UNKNOWN").upper()


def plan_fixes(items, mined):
    """策略库：规则码 -> 修复动作。返回 (ops, unresolved)。"""
    ops, unresolved = [], []
    seen = set()
    for it in items:
        rule = rule_of(it)
        prims = it.get("primitives") or []
        if any(k in rule for k in WIRE_REMOVAL_RULES):
            applied = False
            for p in prims:
                pid = p.get("primitiveId")
                if not pid or pid in seen:
                    continue
                seen.add(pid)
                ops.append({"action": "removeWire", "primitiveId": pid,
                            "reason": f"{rule} 悬空导线"})
                applied = True
            if not applied:
                unresolved.append(it)
        else:
            unresolved.append(it)
    return ops, unresolved


def converged(drc):
    return (drc.get("count") or 0) == 0


def main():
    ap = argparse.ArgumentParser(description="DRC 闭环收敛")
    ap.add_argument("--design", required=True, help="含故意故障的需求单")
    ap.add_argument("--report", help="收敛过程报告")
    ap.add_argument("--prefix", default=gen.DEFAULT_PREFIX)
    ap.add_argument("--max-rounds", type=int, default=MAX_ROUNDS,
                    help=f"最大收敛轮次，默认 {MAX_ROUNDS}。设 0 可用于验证不谎报")
    ap.add_argument("--keep-session", action="store_true")
    ap.add_argument("--chaos", action="store_true",
                    help="安全网自检：每轮只发一个必定失败的动作，用于验证止损分支")
    args = ap.parse_args()

    ok, _ = preflight.check()
    if not ok:
        print("\n环境不满足，已终止。")
        return 2

    try:
        design = gen.load_design(args.design)
    except Exception as exc:
        print(f"\n需求单有误: {exc}")
        return 2

    design["title"] = gen.unique_title(design, args.prefix)
    root = gen.project_root()
    proj_path = os.path.join(root, design["title"], design["title"] + ".eprj3")

    # 阶段 1：建工程（与生成流程相同的两阶段做法）
    session = None
    try:
        session = lceda_cli.open_session(headless=True)
        invoke_js(session, render(CREATE_TEMPLATE, design), timeout=180)
    except Exception as exc:
        print(f"\n建工程失败: {exc}")
        return 3
    finally:
        if session and not args.keep_session:
            lceda_cli.close_session(session)

    if not gen.wait_project_ready(proj_path):
        print(f"\n工程文件未落盘: {proj_path}")
        return 3

    # 阶段 2：同一会话内 build -> 修复 -> 重跑到收敛
    rounds = []
    session2 = None
    try:
        session2 = lceda_cli.open_session(path=proj_path, headless=True)
        built = invoke_js(session2, render(CONVERGE_TEMPLATE, design, "build"), timeout=600)
        mined = {f["primitiveId"] for f in built.get("faults") or []}
        drc = built.get("drc") or {}
        if not mined:
            print("\n警告：需求单里的 faults 一条都没注入成功，本次收敛没有可验证对象")
        rounds.append({"round": 0, "drc": drc.get("count", -1),
                       "byType": drc.get("byType") or {}, "ops": [],
                       "injectedFaults": sorted(mined),
                       "wires": len(built.get("wires") or [])})

        same_rule_no_progress = 0
        last_rules = None
        stop_reason = "drc-clean" if converged(drc) else None

        for r in range(1, max(args.max_rounds, 0) + 1):
            if converged(drc):
                stop_reason = "drc-clean"
                break

            items = drc.get("items") or []
            rules = sorted({rule_of(i) for i in items})
            ops, unresolved = plan_fixes(items, mined)

            if args.chaos:
                # 自检模式：把真实动作换成必定失败的假动作。
                # 用途是验证「同策略连续无效 -> 止损」这条安全网真的会触发，
                # 而不是只停留在代码路径上。
                ops = [{"action": "removeWire",
                        "primitiveId": "0000000000000000",
                        "reason": "chaos: 故意无效动作"}]

            if not ops:
                stop_reason = f"no-strategy: {', '.join(rules) or '未知规则'}"
                rounds[-1]["note"] = stop_reason
                break

            fixed = invoke_js(session2, render(CONVERGE_TEMPLATE,
                                               dict(design, ops=ops), "fix"),
                              timeout=600)
            prev = drc.get("count") or 0
            drc = fixed.get("drc") or {}
            now = drc.get("count") or 0

            rounds.append({
                "round": r, "drc": now, "byType": drc.get("byType") or {},
                "ops": [{"action": o["action"], "primitiveId": o["primitiveId"],
                         "reason": o["reason"]} for o in ops],
                "opsResult": fixed.get("ops"),
                "unresolved": [{"rule": rule_of(i)} for i in unresolved],
            })

            if now >= prev:
                same_rule_no_progress += 1
            else:
                same_rule_no_progress = 0

            if rules == last_rules and same_rule_no_progress >= STOP_LOSS_ROUNDS:
                stop_reason = (f"止损: {', '.join(rules)} 连续 {STOP_LOSS_ROUNDS} 轮无改善")
                break
            last_rules = rules

        final = fixed if 'fixed' in dir() else built
    except Exception as exc:
        print(f"\n收敛过程失败: {exc}")
        return 3
    finally:
        if session2 and not args.keep_session:
            lceda_cli.close_session(session2)

    # 判定：DRC 归零 + 网表与需求单一致，两者都要
    problems = []
    final_drc = final.get("drc") or {}
    if not converged(final_drc):
        problems.append(f"DRC 未归零：{final_drc.get('count')} 条 "
                        f"{json.dumps(final_drc.get('byType') or {}, ensure_ascii=False)}")

    nets = gen.parse_netlist(final.get("netlist") or "")
    for w in design.get("wires", []):
        name = w["net"]
        expected = {tuple(p.split(".", 1)) for p in w["pins"]}
        actual = set(nets.get(name) or [])
        if expected != actual:
            problems.append(f"网络 {name} 引脚不符：" +
                            f"期望 {sorted(expected)} / 实际 {sorted(actual)}")

    print("\n=== 收敛过程 ===")
    for rd in rounds:
        ops = rd.get("ops") or []
        tag = f"第 {rd['round']} 轮" if rd["round"] else "初始图"
        line = f"  {tag}: DRC {rd['drc']} 条"
        if rd.get("byType"):
            line += f"  {json.dumps(rd['byType'], ensure_ascii=False)}"
        print(line)
        for o in ops:
            print(f"      修复 {o['reason']} -> 删除导线 {o['primitiveId'][:12]}")
        if rd.get("note"):
            print(f"      {rd['note']}")

    total = len(rounds) - 1
    print(f"\n收敛轮次: {max(total, 0)} / 上限 {args.max_rounds}")
    if stop_reason:
        print(f"停止原因: {stop_reason}")

    if problems:
        print("\n=== 判定: FAIL ===")
        for p in problems:
            print(f"  - {p}")
    else:
        print("\n=== 判定: PASS ===")
        print("  DRC 归零，网表与需求单一致（不是靠布尔返回值判的）")

    if args.report:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)) or ".", exist_ok=True)
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump({
                "design": args.design,
                "project": design["title"],
                "rounds": rounds,
                "stopReason": stop_reason,
                "maxRounds": args.max_rounds,
                "problems": problems,
                "passed": not problems,
                "finalDrc": final.get("drc"),
            }, f, ensure_ascii=False, indent=2)
        print(f"报告已写入: {args.report}")

    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
