"""skill 自检：验证"规则写了没有、守卫真的拦不拦、判定逻辑对不对"。

只做只读检查，不改任何图纸。用法：
    python skill/scripts/selfcheck.py

覆盖三类：
  A. 文档契约：SKILL.md / references 里必须有那几条硬规则（防止文档被改丢）
  B. 代码契约：gen.py 的守卫真的会拒绝"整页重画"；模板能通过 JS 语法检查
  C. 判定逻辑：reflow 的"块外零改动 / 网络不乱"用构造数据做正反用例

不能自动验证的（必须人看图）：画得好不好看、符号朝向对不对、间距合不合适。
"""

import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    return ok


# ------------------------------------------------------------------ A 文档契约
def check_docs():
    skill = io.open(os.path.join(ROOT, "skill", "SKILL.md"), encoding="utf-8").read()
    ref = io.open(os.path.join(ROOT, "skill", "references", "inplace-revision.md"),
                  encoding="utf-8").read()

    rules = [
        ("禁止整页重画（铁律）", "整页重画哪怕画得更好，也算越权"),
        ("--full 才允许整页", "--full"),
        ("--into auto 用法", "--into auto"),
        ("符号朝向判据表", "引线在该端的方向"),
        ("符号必须朝外", "符号必须**朝外**"),
        ("相邻脚不许放宽符号", "相邻脚不许放宽符号"),
        ("蓝字只能靠显示开关", "显示 → 网络名称"),
        ("改图四步", "改图的四步"),
        ("先备份", "先备份"),
        ("只读网表查询", "query_net.py"),
        ("user 会话 path 恒为 null", "path` 恒为 `null"),
        ("启动与接管 EDA", "open_eda.py"),
        ("已在运行不再 open", "已在运行时绝不再 `open`"),
        ("不要用 Start-Process 启动", "不要用 `Start-Process"),
        ("session close 不关窗口", "`session close` 只关会话、不关窗口"),
    ]
    for name, needle in rules:
        check("文档/" + name, needle in skill, "SKILL.md 缺: " + needle)

    for name, needle in [
        ("改图四步复盘", "十、改图四步"),
        ("蓝字删不掉实测", "不要用\"去名\"来消叠字"),
        ("改规则先小范围跑", "第一次运行，只挑一个器件"),
    ]:
        check("文档/" + name, needle in ref, "inplace-revision.md 缺: " + needle)


# ------------------------------------------------------------------ B 代码契约
def check_py():
    for f in ("gen.py", "reflow.py", "revise_inplace.py", "query_net.py",
              "lceda_cli.py", "open_eda.py"):
        p = os.path.join(HERE, f)
        r = subprocess.run([sys.executable, "-m", "py_compile", p],
                           capture_output=True, text=True)
        check("语法/" + f, r.returncode == 0, r.stderr[-200:])


def check_js():
    import gen
    design = json.load(io.open(os.path.join(ROOT, "cases", "g-mcu-auto", "design.json"),
                               encoding="utf-8"))
    design["reuse"] = {"mode": "partial", "redraw": ["C3"]}
    src = gen.render(gen.BUILD_TEMPLATE, design)
    fd, path = tempfile.mkstemp(suffix=".js")
    os.close(fd)
    try:
        io.open(path, "w", encoding="utf-8").write("async function m(){\n" + src + "\n}\n")
        r = subprocess.run(["node", "--check", path], capture_output=True, text=True)
        check("语法/build.js.tmpl（渲染后）", r.returncode == 0, r.stderr[-200:])
    finally:
        os.unlink(path)

    probe = io.open(os.path.join(HERE, "js", "query_net.js"), encoding="utf-8").read()
    fd2, path2 = tempfile.mkstemp(suffix=".js")
    os.close(fd2)
    try:
        io.open(path2, "w", encoding="utf-8").write("async function m(){\n" + probe + "\n}\n")
        r2 = subprocess.run(["node", "--check", path2], capture_output=True, text=True)
        check("语法/js/query_net.js", r2.returncode == 0, r2.stderr[-200:])
    finally:
        os.unlink(path2)


def check_guard():
    """守卫：同名工程已存在时，不带 --redraw 的 --into 必须被拒绝。"""
    import gen
    proj = gen.latest_project()
    if not proj:
        check("守卫/拒绝整页重画", False, "本机没有工程，跳过（无法验守卫）")
        return
    design_path = os.path.join(ROOT, "cases", "g-mcu-auto", "design.json")
    r = subprocess.run([sys.executable, os.path.join(HERE, "gen.py"),
                        "--design", design_path, "--into", proj],
                       capture_output=True, text=True, encoding="utf-8",
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    out = (r.stdout or "") + (r.stderr or "")
    ok = r.returncode != 0 and "拒绝整页重画" in out
    check("守卫/拒绝整页重画", ok, f"退出码={r.returncode}；输出片段={out.strip()[-120:]}")


# ------------------------------------------------------------------ C 判定逻辑
def check_reflow_logic():
    import reflow

    pre = {
        "components": [{"designator": "U1", "primitiveId": "a", "x": 100, "y": 100, "rotation": 0},
                       {"designator": "C3", "primitiveId": "b", "x": 200, "y": 200, "rotation": 180}],
        "wires": [{"primitiveId": "w1", "net": "GND", "line": [10, 10, 20, 10]},
                  {"primitiveId": "w2", "net": "+3V3", "line": [200, 200, 240, 200]}],
        "flags": [{"primitiveId": "f1", "net": "GND", "x": 20, "y": 10}],
        "labels": [{"primitiveId": "l1", "net": "GND", "x": 15, "y": 10}],
    }
    post_same = json.loads(json.dumps(pre))
    removed = [{"kind": "component", "designator": "C3"},
               {"kind": "wire", "net": "+3V3", "line": [200, 200, 240, 200]}]
    post_same["components"] = [post_same["components"][0],
                               {"designator": "C3", "primitiveId": "b2", "x": 210, "y": 200,
                                "rotation": 180}]
    post_same["wires"] = [post_same["wires"][0]]

    p, _ = reflow.check_outside_untouched(pre, post_same, removed)
    check("判定/C3 改动被豁免、块外零改动", not p, str(p))

    # 反例：块外器件被挪了 → 必须报错
    post_bad = json.loads(json.dumps(post_same))
    post_bad["components"][0]["x"] = 130
    p2, _ = reflow.check_outside_untouched(pre, post_bad, removed)
    check("判定/块外器件被挪必须 FAIL", any("U1" in x for x in p2), str(p2))

    # 反例：身份键变了（删旧建新）→ 必须报错
    post_bad2 = json.loads(json.dumps(post_same))
    post_bad2["components"][0]["primitiveId"] = "zzz"
    p3, _ = reflow.check_outside_untouched(pre, post_bad2, removed)
    check("判定/块外身份键变化必须 FAIL", any("身份键" in x for x in p3), str(p3))

    # 网络：变化只落在点名位号 → 通过
    NL = "(\nGND\nC3-1\nU1-47\n)\n(\n+3V3\nC3-2\nU1-48\n)\n"
    ok_nets = reflow.check_nets(NL, NL, ["C3"])
    check("判定/网络未变则通过", not ok_nets, str(ok_nets))

    # 网络：未点名位号的引脚被拉进别的网 → 必须报错
    NL2 = "(\nGND\nC3-1\nU1-47\nU1-63\n)\n(\n+3V3\nC3-2\nU1-48\n)\n"
    bad_nets = reflow.check_nets(NL, NL2, ["C3"])
    check("判定/牵动未点名位号必须 FAIL", any("U1" in x for x in bad_nets), str(bad_nets))


def check_cases():
    for c in ("h-inplace", "i-reflow"):
        p = os.path.join(ROOT, "cases", c, "run.sh")
        check(f"用例/{c} 存在", os.path.isfile(p), p)


def main():
    check_docs()
    check_py()
    try:
        check_js()
    except Exception as exc:
        check("语法/build.js.tmpl（渲染后）", False, str(exc))
    try:
        check_guard()
    except Exception as exc:
        check("守卫/拒绝整页重画", False, str(exc))
    try:
        check_reflow_logic()
    except Exception as exc:
        check("判定逻辑", False, str(exc))
    check_cases()

    width = max(len(n) for n, _, _ in RESULTS)
    bad = 0
    print("\n=== skill 自检 ===")
    for name, ok, detail in RESULTS:
        if not ok:
            bad += 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:<{width}}  {'' if ok else detail}")
    print(f"\n{len(RESULTS) - bad}/{len(RESULTS)} 通过")
    if bad:
        print("\n=== 判定: FAIL ===")
        return 1
    print("\n=== 判定: PASS ===")
    print("说明：自检只证明「机制与规则在位」，画得好不好看必须人看图（自动判不了）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
