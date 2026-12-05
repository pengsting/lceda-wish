"""案例 B：增量改版编排。

用法:
    python revise.py --base ../cases/b-revise/base.json \
                     --revise ../cases/b-revise/revise.json \
                     --out ../cases/b-revise/out

做三件事：
1. 用 base.json 生成基线工程，产出约束账本
2. 用 revise.json 生成改版工程，并按账本做锁定校验
3. 对比两份账本，判定「未授权区域零改动」是否成立
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GEN = os.path.join(HERE, "gen.py")


def run_gen(design, ledger, report, lock=None):
    cmd = [sys.executable, GEN, "--design", design,
           "--ledger", ledger, "--report", report]
    if lock:
        cmd += ["--lock", lock]
    proc = subprocess.run(cmd)
    return proc.returncode


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main():
    ap = argparse.ArgumentParser(description="增量改版：基线 -> 改版 -> 锁定校验")
    ap.add_argument("--base", required=True, help="基线需求单")
    ap.add_argument("--revise", required=True, help="改版需求单")
    ap.add_argument("--out", required=True, help="账本与报告输出目录")
    ap.add_argument("--reuse-base", action="store_true",
                    help="基线账本已存在则跳过重新生成")
    args = ap.parse_args()

    out = os.path.abspath(args.out)
    os.makedirs(out, exist_ok=True)
    ledger_base = os.path.join(out, "ledger.base.json")
    ledger_rev = os.path.join(out, "ledger.revise.json")
    report_base = os.path.join(out, "report.base.json")
    report_rev = os.path.join(out, "report.revise.json")

    if args.reuse_base and os.path.exists(ledger_base):
        print(f"[1/3] 复用已有基线账本: {ledger_base}")
    else:
        print("[1/3] 生成基线工程")
        if run_gen(args.base, ledger_base, report_base) != 0:
            print("\n=== 判定: FAIL ===\n基线生成失败，改版无从谈起")
            return 1

    print("\n[2/3] 生成改版工程（按基线账本锁定）")
    code = run_gen(args.revise, ledger_rev, report_rev, lock=ledger_base)
    if code != 0:
        print("\n=== 判定: FAIL ===\n改版生成失败或触发了锁定约束")
        return 1

    print("\n[3/3] 账本比对")
    base = load(ledger_base)
    rev = load(ledger_rev)

    old_c = {c["designator"]: c for c in base["components"]}
    new_c = {c["designator"]: c for c in rev["components"]}

    identity = ("uniqueId", "lcsc", "x", "y")
    kept, changed, added = [], [], []
    for d, c in new_c.items():
        if d not in old_c:
            added.append(d)
        elif all(c.get(k) == old_c[d].get(k) for k in identity):
            kept.append(d)
        else:
            changed.append(d)
    removed = [d for d in old_c if d not in new_c]

    old_n, new_n = base.get("nets") or {}, rev.get("nets") or {}
    same_nets = [n for n in new_n
                 if n in old_n and sorted(map(tuple, old_n[n])) == sorted(map(tuple, new_n[n]))]
    new_nets = [n for n in new_n if n not in old_n]
    gone_nets = [n for n in old_n if n not in new_n]

    print("\n=== 改版报告 ===")
    print(f"  基线工程 : {base.get('title')}  器件 {len(old_c)}  网络 {len(old_n)}")
    print(f"  改版工程 : {rev.get('title')}  器件 {len(new_c)}  网络 {len(new_n)}")
    print(f"\n  锁定未动 : {len(kept)} 个器件  ({', '.join(sorted(kept)) or '无'})")
    print(f"  新增器件 : {len(added)} 个  ({', '.join(sorted(added)) or '无'})")
    print(f"  被改动   : {len(changed)} 个  ({', '.join(sorted(changed)) or '无'})")
    print(f"  被删除   : {len(removed)} 个  ({', '.join(sorted(removed)) or '无'})")
    print(f"  网络未变 : {len(same_nets)} 个  ({', '.join(sorted(same_nets)) or '无'})")
    print(f"  网络新增 : {len(new_nets)} 个  ({', '.join(sorted(new_nets)) or '无'})")
    print(f"  网络消失 : {len(gone_nets)} 个  ({', '.join(sorted(gone_nets)) or '无'})")

    problems = []
    if changed:
        problems.append(f"锁定器件被改动：{', '.join(sorted(changed))}")
    if removed:
        problems.append(f"锁定器件被删除：{', '.join(sorted(removed))}")
    if gone_nets:
        problems.append(f"锁定网络消失：{', '.join(sorted(gone_nets))}")
    if not added and not new_nets:
        problems.append("改版没有产生任何新增（需求单与基线一致）")

    for name in ("LED_A", "LED_K"):
        if name in old_n and name not in same_nets:
            problems.append(f"锁定网络 {name} 引脚集合变了")

    if problems:
        print("\n=== 判定: FAIL ===")
        for p in problems:
            print(f"  - {p}")
        return 1

    print("\n=== 判定: PASS ===")
    print("  未授权区域零改动；新增部分已生效；两次生成均通过网表与 DRC 断言")
    return 0


if __name__ == "__main__":
    sys.exit(main())
