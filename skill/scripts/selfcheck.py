"""skill 自检：验证"规则写了没有、守卫真的拦不拦、判定逻辑对不对"。

只做只读检查，不改任何图纸。用法：
    python skill/scripts/selfcheck.py

覆盖三类：
  A. 独立套件：检查入口和本机审查资源
  B. 代码契约：gen.py 的守卫真的会拒绝"整页重画"；模板能通过 JS 语法检查
  C. 判定逻辑：reflow 的"块外零改动 / 网络不乱"用构造数据做正反用例

不能自动验证的（必须人看图）：画得好不好看、符号朝向对不对、间距合不合适。
"""

import io
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))
SKILL_DIR = os.path.dirname(HERE)
ROOT = os.path.dirname(SKILL_DIR)
sys.path.insert(0, HERE)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    return ok


# ------------------------------------------------------------------ A 文档契约
def check_docs():
    import review_web

    skill = io.open(os.path.join(SKILL_DIR, "SKILL.md"), encoding="utf-8").read()
    paths = set(re.findall(r"\]\((references/[^)\s#]+)", skill))
    paths.update(re.findall(r"scripts/[a-z_]+\.py", skill))
    missing = [path for path in sorted(paths) if not os.path.isfile(os.path.join(SKILL_DIR, path))]
    check("套件/SKILL.md 的参照与命令可用", bool(paths) and not missing, ", ".join(missing))

    missing_assets = [name for name, _ in review_web.ASSETS.values()
                      if not (review_web.ASSET_DIR / name).is_file()]
    check("套件/本机审查资源齐全", not missing_assets, ", ".join(missing_assets))


# ------------------------------------------------------------------ B 代码契约
def check_py():
    for f in ("gen.py", "reflow.py", "revise_inplace.py", "query_net.py",
              "lceda_cli.py", "open_eda.py", "review_web.py"):
        p = os.path.join(HERE, f)
        r = subprocess.run([sys.executable, "-m", "py_compile", p],
                           capture_output=True, text=True)
        check("语法/" + f, r.returncode == 0, r.stderr[-200:])


def check_js():
    import gen
    design = {"title": "selfcheck", "reuse": {"mode": "partial", "redraw": ["C3"]}}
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
    """守卫：在访问工程文件前拒绝不带 --redraw 的 --into。"""
    design = {
        "title": "guard-selfcheck",
        "components": [{"designator": "R1", "lcsc": "C25804"}],
        "wires": [{"pins": ["R1.1", "R1.2"], "net": "CHECK"}],
    }
    with tempfile.TemporaryDirectory() as folder:
        design_path = os.path.join(folder, "design.json")
        with open(design_path, "w", encoding="utf-8") as design_file:
            json.dump(design, design_file)
        r = subprocess.run([sys.executable, os.path.join(HERE, "gen.py"),
                            "--design", design_path, "--into", "guard-selfcheck"],
                           capture_output=True, text=True, encoding="utf-8",
                           env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    out = (r.stdout or "") + (r.stderr or "")
    ok = r.returncode != 0 and "拒绝整页重画" in out
    check("守卫/拒绝整页重画", ok, f"退出码={r.returncode}；输出片段={out.strip()[-120:]}")


def check_session_scope():
    from gen import session_blocker

    with tempfile.TemporaryDirectory() as home:
        project = os.path.join(home, "board", "board.eprj3")
        other = os.path.join(home, "other", "other.eprj3")
        bridge = [{"origin": "cli", "status": "closed", "headless": True, "path": project}]
        check("会话/已关闭的工作阶段不拦新建", not session_blocker(project, bridge, False))
        target = {"origin": "user", "status": "alive", "sessionId": "gui", "headless": False,
                  "title": "board | EDA"}
        check("会话/同名 GUI 即使路径为空仍拦写", bool(session_blocker(project, [target], True)))
        active = {"origin": "cli", "status": "alive", "headless": True, "path": project}
        check("会话/目标工程已被独立会话打开仍拦写", bool(session_blocker(project, [active], True)))
        visible = {"origin": "cli", "status": "alive", "headless": False, "path": other}
        check("会话/可识别的其他 GUI 依选项放行",
              bool(session_blocker(project, [visible], False)) and not session_blocker(project, [visible], True))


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


def check_block_wiring():
    import design_check

    supply = {
        "net": "+3V3",
        "pins": ["U1.1", "R1.1", "C1.1", "J1.1"],
        "routes": [["U1.1", "R1.1"]],
    }
    design = {
        "title": "block-wiring-check",
        "wiringStyle": "pin-labels",
        "components": [
            {"designator": ref, "lcsc": lcsc, "x": x, "y": y}
            for ref, lcsc, x, y in (
                ("U1", "C82942", 100, 100), ("R1", "C25804", 200, 100),
                ("C1", "C14663", 150, 60), ("J1", "C37208", 400, 100),
            )
        ],
        "schematicBlocks": [
            {"title": "稳压", "note": "本地供电", "bounds": [50, 30, 250, 200],
             "components": ["U1", "R1", "C1"]},
            {"title": "接口", "note": "输出电源", "bounds": [350, 30, 450, 200],
             "components": ["J1"]},
        ],
        "wires": [supply],
    }
    errors, _, _ = design_check.validate(design)
    check("分区/少量实线不能掩盖孤立器件",
          len(errors) == 1 and "C1" in errors[0] and "J1" not in errors[0], str(errors))
    supply["routes"].append(["C1.1", [150, 100]])
    errors, _, _ = design_check.validate(design)
    check("分区/区内直连，跨区可用网标", not errors, str(errors))

    supply["routes"].append(["U1.1", [110, 80], [115, 85], "R1.1"])
    errors, _, _ = design_check.validate(design)
    check("分区/已知坐标的斜线在打开 EDA 前被拦下",
          any("第 2 段" in error for error in errors), str(errors))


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
    check_block_wiring()
    check_session_scope()
    if os.path.isdir(os.path.join(ROOT, "cases")):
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
