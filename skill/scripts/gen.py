"""从需求单生成嘉立创EDA工程（原理图 + PCB + 制造文件）。

用法:
    python gen.py --design ../../cases/a-coldstart/design.json
    python gen.py --design design.json --report out/report.json --keep-session

流程分两阶段：先在会话 A 建工程并关闭，再用 open --path 全新打开工程。
同会话内 createProject + openProject 会让工程里出现两套同名 Board。
"""

import argparse
import base64
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lceda_cli
import preflight

BUILD_TEMPLATE = os.path.join(HERE, "js", "build.js.tmpl")
CREATE_TEMPLATE = os.path.join(HERE, "js", "create_project.js.tmpl")

DEFAULT_PREFIX = "preston"


def project_root():
    home = os.path.expanduser("~")
    return os.path.join(home, "Documents", "LCEDA-Pro", "projects")


def load_design(path):
    with open(path, encoding="utf-8") as f:
        design = json.load(f)

    if not design.get("components"):
        raise ValueError("design.components 为空，没有器件可放")
    if not isinstance(design.get("wires", []), list):
        raise ValueError("design.wires 必须是数组")

    for idx, c in enumerate(design["components"]):
        for key in ("designator", "lcsc"):
            if not c.get(key):
                raise ValueError(f"components[{idx}] 缺少 {key}")
        c.setdefault("x", 300)
        c.setdefault("y", 200 + idx * 100)

    for idx, w in enumerate(design.get("wires", [])):
        pins = w.get("pins") or []
        if len(pins) != 2:
            raise ValueError(f"wires[{idx}] 必须是两引脚连接")
        if not w.get("net"):
            raise ValueError(f"wires[{idx}] 缺少 net")

    board = design.setdefault("board", {})
    board.setdefault("width", 30)
    board.setdefault("height", 20)

    return design


def unique_title(design, prefix):
    """统一加前缀，并在目录已存在时加序号，避免 createProject 因重名失败。"""
    root = project_root()
    base = (design.get("title") or "gen").strip() or "gen"
    stem = f"{prefix}-{base}" if prefix else base
    candidate = stem
    idx = 2
    while os.path.exists(os.path.join(root, candidate)):
        candidate = f"{stem}-{idx}"
        idx += 1
    return candidate


def render(template_path, design):
    with open(template_path, encoding="utf-8") as f:
        tpl = f.read()
    return tpl.replace("__DESIGN_JSON__", json.dumps(design, ensure_ascii=False))


def parse_netlist(text):
    """解析 Protel2 网表，返回 {网络名: [(位号, 引脚号), ...]}。"""
    nets = {}
    in_components = False
    current = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line == "[":
            in_components = True
            continue
        if line == "]":
            in_components = False
            current = None
            continue
        if in_components:
            continue
        if line == "(":
            current = None
            continue
        if line == ")":
            current = None
            continue
        if line == "*" or line.startswith("PROTEL"):
            continue
        if current is None:
            current = line
            nets[current] = []
            continue
        parts = line.split()
        if parts and "-" in parts[0]:
            des, pin = parts[0].split("-", 1)
            nets[current].append((des, pin))

    return nets


def verify(design, result):
    """返回 (problems, warnings)。problems 决定 PASS/FAIL；warnings 只如实提示。"""
    problems = []
    warnings = []

    drc = result.get("drc") or {}
    if drc.get("count", -1) != 0:
        by_type = drc.get("byType") or {}
        problems.append(
            f"原理图 DRC 未清零：{drc.get('count')} 条 {json.dumps(by_type, ensure_ascii=False)}"
        )

    pcb = result.get("pcb") or {}
    pdrc = pcb.get("drc") or {}
    if not pcb.get("imported"):
        problems.append("原理图器件未导入 PCB")
    if pdrc.get("count", -1) != 0:
        warnings.append(f"PCB DRC 未清零：{pdrc.get('count')} 条（自动布线未达可用状态）")
    routing = pcb.get("routing") or {}
    if routing.get("successNetsCount", 0) < routing.get("totalNetsCount", 0):
        failed = routing.get("failedNets") or []
        warnings.append(
            f"自动布线未完成：成功 {routing.get('successNetsCount', 0)} 条 / "
            f"共 {routing.get('totalNetsCount', 0)} 条，失败网络 {', '.join(failed) or '未知'}"
        )

    nets = parse_netlist(result.get("netlist") or "")
    for w in design.get("wires", []):
        name = w["net"]
        if name not in nets:
            problems.append(f"网表缺少网络 {name}")
            continue
        expected = {tuple(p.split(".", 1)) for p in w["pins"]}
        actual = set(nets[name])
        if expected != actual:
            missing = expected - actual
            extra = actual - expected
            detail = []
            if missing:
                detail.append("缺失 " + ", ".join(sorted(".".join(x) for x in missing)))
            if extra:
                detail.append("多出 " + ", ".join(sorted(".".join(x) for x in extra)))
            problems.append(f"网络 {name} 引脚不匹配：" + "；".join(detail))

    artifacts = result.get("artifacts") or {}
    for key, label in (("bom", "BOM"), ("pickplace", "坐标文件"), ("gerber", "Gerber")):
        item = artifacts.get(key)
        if not item or not item.get("b64"):
            problems.append(f"{label} 未生成（{artifacts.get(key + 'Err', '无返回')}）")

    return problems, warnings


def write_artifacts(result, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for key, item in (result.get("artifacts") or {}).items():
        if not isinstance(item, dict) or not item.get("b64"):
            continue
        path = os.path.join(out_dir, item.get("name") or f"{key}.bin")
        with open(path, "wb") as f:
            f.write(base64.b64decode(item["b64"]))
        written.append((key, path, os.path.getsize(path)))
    return written


def wait_project_ready(proj_path, timeout=30):
    for _ in range(timeout):
        if os.path.exists(proj_path):
            return True
        time.sleep(1)
    return False


def run_stage(template_path, design, session, timeout):
    js_source = render(template_path, design)
    fd, js_path = tempfile.mkstemp(suffix=".js", prefix="build_")
    os.close(fd)
    try:
        with open(js_path, "w", encoding="utf-8") as f:
            f.write(js_source)
        return lceda_cli.invoke(session, js_path, timeout=timeout)
    finally:
        os.unlink(js_path)


def main():
    ap = argparse.ArgumentParser(description="从需求单生成嘉立创EDA工程")
    ap.add_argument("--design", required=True, help="需求单 JSON 路径")
    ap.add_argument("--report", help="把完整结果写入该 JSON 文件")
    ap.add_argument("--out-dir", help="制造文件输出目录，默认与报告同目录")
    ap.add_argument("--keep-session", action="store_true", help="保留会话便于排查")
    ap.add_argument("--prefix", default=DEFAULT_PREFIX,
                    help=f"工程名前缀，默认 {DEFAULT_PREFIX}")
    args = ap.parse_args()

    ok, _ = preflight.check()
    if not ok:
        print("\n环境不满足，已终止。")
        return 2

    try:
        design = load_design(args.design)
    except Exception as exc:
        print(f"\n需求单有误: {exc}")
        return 2

    wanted = design.get("title")
    design["title"] = unique_title(design, args.prefix)
    if wanted and design["title"] != wanted:
        print(f"\n工程名「{wanted}」已存在，本次使用「{design['title']}」")

    root = project_root()
    proj_dir = os.path.join(root, design["title"])
    proj_path = os.path.join(proj_dir, design["title"] + ".eprj3")

    session = None
    session2 = None
    try:
        session = lceda_cli.open_session(headless=True)
        run_stage(CREATE_TEMPLATE, design, session, timeout=180)
    except Exception as exc:
        print(f"\n建工程失败: {exc}")
        return 3
    finally:
        if session and not args.keep_session:
            lceda_cli.close_session(session)

    if not wait_project_ready(proj_path):
        print(f"\n工程文件未落盘: {proj_path}")
        return 3

    try:
        session2 = lceda_cli.open_session(path=proj_path, headless=True)
        result = run_stage(BUILD_TEMPLATE, design, session2, timeout=1500)
    except Exception as exc:
        print(f"\n生成失败: {exc}")
        return 3
    finally:
        if session2 and not args.keep_session:
            lceda_cli.close_session(session2)

    out_dir = args.out_dir or (os.path.dirname(os.path.abspath(args.report)) if args.report else proj_dir)
    artifact_dir = os.path.join(out_dir, "artifacts")
    written = write_artifacts(result, artifact_dir)

    problems, warnings = verify(design, result)

    print("\n=== 生成结果 ===")
    print(f"工程名  : {design['title']}")
    print(f"工程路径: {proj_path if os.path.exists(proj_path) else '（未在默认位置找到）'}")
    print(f"板子    : {result.get('boardName')}")
    print(f"原理图  : {result.get('schematicName')} / {result.get('pageName')}")
    print(f"PCB     : {result.get('pcbName')}")

    comps = result.get("components") or []
    print(f"器件    : {len(comps)}")
    for c in comps:
        print(f"  {c.get('designator'):<4} {c.get('lcsc'):<8} {c.get('name')}")

    nets = parse_netlist(result.get("netlist") or "")
    print(f"网络    : {len(nets)}")
    for name, pins in nets.items():
        joined = ", ".join(f"{d}-{p}" for d, p in pins)
        print(f"  {name:<10} {joined}")

    drc = result.get("drc") or {}
    pcb = result.get("pcb") or {}
    pdrc = pcb.get("drc") or {}
    routing = pcb.get("routing") or {}
    print(f"DRC     : 原理图 {drc.get('count')} 条 / PCB {pdrc.get('count')} 条")
    print(f"PCB     : 导入 {pcb.get('imported')} / 布线 {routing.get('successNetsCount')}"
          f" of {routing.get('totalNetsCount')} / 板框 {pcb.get('frameRect')}")

    if written:
        print(f"制造文件: {artifact_dir}")
        for key, path, size in written:
            print(f"  {key:<10} {os.path.basename(path):<18} {size} 字节")

    if warnings:
        print("\n已知限制（不计入判定）:")
        for w in warnings:
            print(f"  ! {w}")

    if problems:
        print("\n=== 判定: FAIL ===")
        for p in problems:
            print(f"  - {p}")
    else:
        print("\n=== 判定: PASS ===")

    if args.report:
        slim = dict(result)
        slim.pop("artifacts", None)
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(
                {"design": args.design, "result": slim, "problems": problems,
                 "warnings": warnings, "passed": not problems,
                 "artifacts": [{"key": k, "path": p, "size": s} for k, p, s in written]},
                f, ensure_ascii=False, indent=2,
            )
        print(f"报告已写入: {args.report}")

    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
