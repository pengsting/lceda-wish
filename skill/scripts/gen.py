"""从需求单生成嘉立创EDA工程。

用法:
    python gen.py --design ../../cases/a-coldstart/design.json
    python gen.py --design design.json --report out.json --keep-session
"""

import argparse
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lceda_cli
import preflight

TEMPLATE = os.path.join(HERE, "js", "build.js.tmpl")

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

    return design


def render_js(design):
    with open(TEMPLATE, encoding="utf-8") as f:
        tpl = f.read()
    payload = json.dumps(design, ensure_ascii=False)
    return tpl.replace("__DESIGN_JSON__", payload)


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
    problems = []
    drc = result.get("drc") or {}
    count = drc.get("count", -1)
    if count != 0:
        by_type = drc.get("byType") or {}
        problems.append(f"DRC 未清零：{count} 条 {json.dumps(by_type, ensure_ascii=False)}")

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

    return problems


def main():
    ap = argparse.ArgumentParser(description="从需求单生成嘉立创EDA工程")
    ap.add_argument("--design", required=True, help="需求单 JSON 路径")
    ap.add_argument("--report", help="把结果写入该 JSON 文件")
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

    js_source = render_js(design)
    fd, js_path = tempfile.mkstemp(suffix=".js", prefix="build_")
    os.close(fd)
    with open(js_path, "w", encoding="utf-8") as f:
        f.write(js_source)

    session = None
    try:
        session = lceda_cli.open_session(headless=True)
        result = lceda_cli.invoke(session, js_path, timeout=900)
    except Exception as exc:
        print(f"\n生成过程失败: {exc}")
        return 3
    finally:
        os.unlink(js_path)
        if session and not args.keep_session:
            lceda_cli.close_session(session)

    problems = verify(design, result)

    root = project_root()
    proj_path = os.path.join(root, result.get("projectName", ""), result.get("projectName", "") + ".eprj3")
    if not os.path.exists(proj_path):
        proj_path = f"（未在默认位置找到，请检查 {root}）"

    print("\n=== 生成结果 ===")
    print(f"工程名  : {result.get('projectName')}")
    print(f"工程路径: {proj_path}")
    print(f"板子    : {result.get('boardName')}")
    print(f"原理图  : {result.get('schematicName')} / {result.get('pageName')}")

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
    print(f"DRC     : {drc.get('count')} 条 {json.dumps(drc.get('byType') or {}, ensure_ascii=False)}")
    for item in (drc.get("items") or [])[:5]:
        print(f"  {item.get('type')} {item.get('rule')} {item.get('primitives')}")

    if problems:
        print("\n=== 判定: FAIL ===")
        for p in problems:
            print(f"  - {p}")
    else:
        print("\n=== 判定: PASS ===")

    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(
                {"design": args.design, "result": result, "problems": problems,
                 "passed": not problems},
                f, ensure_ascii=False, indent=2,
            )
        print(f"报告已写入: {args.report}")

    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
