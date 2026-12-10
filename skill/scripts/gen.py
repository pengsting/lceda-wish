"""从需求单生成嘉立创EDA工程（原理图 + PCB + 制造文件）。

用法:
    python gen.py --design ../../cases/a-coldstart/design.json
    python gen.py --design design.json --report out/report.json --keep-session

    # 在已有工程里改（不新建）：整页重画
    python gen.py --design design.json --into preston-stm32f103rct6-minsys-auto-42

    # 在已有工程里只重画一小块（其余图元零改动）
    python gen.py --design design.json --into <工程名> --redraw C3

流程分两阶段：先在会话 A 建工程并关闭，再用 open --path 全新打开工程。
同会话内 createProject + openProject 会让工程里出现两套同名 Board。
给了 --into 就跳过建工程阶段，直接打开那个工程改，工程名/UUID 不变。
"""

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)

import lceda_cli
import preflight
import design_check

BUILD_TEMPLATE = os.path.join(HERE, "js", "build.js.tmpl")
CREATE_TEMPLATE = os.path.join(HERE, "js", "create_project.js.tmpl")
ROUTER_JS = os.path.join(HERE, "js", "orthorouter.js")

DEFAULT_PREFIX = "preston"


def count_gui_instances():
    """统计正在跑的 lceda-pro 进程数（GUI 开着同一工程时无头会话读不到网表）。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq lceda-pro.exe"],
            capture_output=True, timeout=20,
        )
        # 中文 Windows 的 tasklist 是 GBK 输出，用 utf-8 解码会抛异常、计数永远是 0
        text = (out.stdout or b"").decode("gbk", "replace")
        return sum(1 for ln in text.splitlines()
                   if "lceda-pro.exe" in ln.lower())
    except Exception:
        return 0


def session_blocker(project, sessions, allow_gui):
    active = [session for session in sessions if session.get("status") == "alive"]
    target = os.path.normcase(os.path.realpath(project))
    if lceda_cli.matching_user_sessions(project, active) or any(
        session.get("path") and os.path.normcase(os.path.realpath(session["path"])) == target
        for session in active
    ):
        return "目標工程已有活動工作階段，請先儲存並關閉該工程。"
    visible = [session for session in active if session.get("headless") is not True]
    if any(not session.get("path") for session in visible):
        return "有無法辨識目標的 EDA 視窗，請先儲存並關閉該視窗。"
    if visible and not allow_gui:
        return "有其他工程的 EDA 視窗。可先關閉，或確認後加 --allow-gui。"
    return None


def project_root():
    home = os.path.expanduser("~")
    return os.path.join(home, "Documents", "LCEDA-Pro", "projects")


def list_projects(prefix=DEFAULT_PREFIX):
    root = project_root()
    if not os.path.isdir(root):
        return []
    out = []
    for name in os.listdir(root):
        if not name.startswith(prefix):
            continue
        if not os.path.exists(os.path.join(root, name, name + ".eprj3")):
            continue
        out.append(os.path.join(root, name))
    out.sort(key=lambda p: os.path.getmtime(p))
    return out


def latest_project(prefix=DEFAULT_PREFIX):
    found = list_projects(prefix)
    return os.path.basename(found[-1]) if found else None


def subset_design(design, redraw):
    """只留被点名位号的器件、以及它们引出的线。

    其余器件不进 components，但它们的引脚会在画图时从已有图页读进来（reuse.mode=partial），
    所以布局仍然对齐到它们身上，不会把它们挪走。
    """
    keep = [str(x).strip() for x in redraw if str(x).strip()]
    known = {c["designator"] for c in design.get("components") or []}
    missing = [d for d in keep if d not in known]
    if missing:
        raise SystemExit(f"需求单里没有这些位号：{', '.join(missing)}")

    comps = [c for c in design.get("components") or [] if c["designator"] in keep]
    wires = [
        w for w in design.get("wires") or []
        if any(p.split(".", 1)[0] in keep for p in w.get("pins") or [])
    ]
    sub = dict(design)
    sub["components"] = comps
    sub["wires"] = wires
    sub["skipPcb"] = True
    sub.pop("schematicBlocks", None)
    sub.pop("schematicPaper", None)
    return sub


def load_design(path):
    with open(path, encoding="utf-8") as f:
        design = json.load(f)

    errors, warnings, _ = design_check.validate(design)
    for w in warnings:
        print(f"[需求单提醒] {w}")
    if errors:
        detail = "\n  - ".join(errors)
        raise ValueError(f"需求单校验未通过，共 {len(errors)} 处：\n  - {detail}")

    for idx, c in enumerate(design["components"]):
        c.setdefault("x", 300)
        c.setdefault("y", 200 + idx * 100)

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
    tpl = tpl.replace("__DESIGN_JSON__", json.dumps(design, ensure_ascii=False))
    if "__ROUTER_JS__" in tpl:
        with open(ROUTER_JS, encoding="utf-8") as f:
            tpl = tpl.replace("__ROUTER_JS__", f.read())
    return tpl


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


def _item_keys(item):
    """给一条 DRC 结果生成若干可匹配的键，供白名单声明使用。"""
    rule = item.get("rule") or item.get("name") or "UNKNOWN"
    keys = [rule, f"{rule}:*"]
    for p in item.get("primitives") or []:
        name = p.get("name")
        des = p.get("designator")
        if des:
            keys.append(f"{rule}:{des}")
            if name:
                keys.append(f"{rule}:{des}.{name}")
        if name:
            keys.append(f"{rule}:{name}")
            base = name.split("(")[0].strip()
            if base and base != name:
                keys.append(f"{rule}:{base}")
        if p.get("primitiveId"):
            keys.append(f"{rule}:{p['primitiveId']}")
    return keys


def split_drc(items, allow):
    """DRC 分成「必须修的错误」和「已声明的可接受警告」。"""
    errors, undeclared, accepted = [], [], []
    allow = set(allow or [])
    for it in items or []:
        kind = (it.get("type") or "").lower()
        if kind in ("error", "fatalerror", "fatal"):
            errors.append(it)
            continue
        hit = next((k for k in _item_keys(it) if k in allow), None)
        if hit:
            accepted.append((it, hit))
        else:
            undeclared.append(it)
    return errors, undeclared, accepted


def result_nets(result):
    if "netPins" in result:
        return {name: [tuple(pin) for pin in pins] for name, pins in result["netPins"].items()}
    return parse_netlist(result.get("netlist") or "")


def print_wiring_summary(result, brief=False):
    components = result.get("components") or []
    nets = result_nets(result)
    print(f"器件    : {len(components)}")
    if not brief:
        for component in components:
            print(f"  {component.get('designator'):<4} {component.get('lcsc') or '':<8} {component.get('name')}")
    print(f"网络    : {len(nets)}")
    if brief:
        print(f"接脚    : {sum(len(pins) for pins in nets.values())}")
        return
    for name, pins in nets.items():
        joined = ", ".join(f"{ref}-{pin}" for ref, pin in pins)
        print(f"  {name:<10} {joined}")


def verify(design, result):
    """返回 (problems, warnings)。problems 决定 PASS/FAIL；warnings 只如实提示。"""
    problems = []
    warnings = []

    blocks = design.get("schematicBlocks") or []
    drawn = result.get("schematicBlocks") or []
    if blocks and len(drawn) != len(blocks):
        problems.append("原理图功能分区读回数量不符")

    drc = result.get("drc") or {}
    items = drc.get("items") or []
    errors, undeclared, accepted = split_drc(items, design.get("allowWarnings"))
    if errors:
        problems.append(f"原理图 DRC 有 {len(errors)} 条错误（type=error/fatal）")
    if undeclared:
        brief = ", ".join(sorted({(i.get("rule") or "?") for i in undeclared}))
        problems.append(
            f"原理图 DRC 有 {len(undeclared)} 条未声明警告（{brief}）；"
            "如属设计本意，需在需求单 allowWarnings 里显式声明"
        )
    for it, key in accepted:
        warnings.append(f"已声明接受：{key}")

    # 按规则整类声明时必须报条数：主控板有几十个未用 I/O，逐脚声明不现实，
    # 但「整类放行」不可无声——条数写进报告，评审能核对是 30 条还是 300 条。
    by_rule = {}
    for it, key in accepted:
        if ":" in key:
            continue
        rule = key.rstrip(":*")
        slot = by_rule.setdefault(rule, {"groups": 0, "pins": 0})
        slot["groups"] += 1
        slot["pins"] += len(it.get("primitives") or [])
    for rule, c in sorted(by_rule.items()):
        warnings.append(
            f"整类声明：{rule} × {c['groups']} 组 / 共 {c['pins']} 个引脚"
            "（理由见需求单 allowWarningsNote）")

    # 本轮只做原理图时（skipPcb），PCB 三项判据整体不参与判定
    if design.get("skipPcb") is not True:
        pcb = result.get("pcb") or {}
        pdrc = pcb.get("drc") or {}
        if not pcb.get("imported"):
            problems.append("原理图器件未导入 PCB")
        if not pcb.get("zoomOk"):
            problems.append("板框未被识别（zoomToBoardOutline 失败），布线无从谈起")
        if design.get("pcbPlacement"):
            placement = pcb.get("placement") or {}
            if placement.get("count") != len(design["components"]):
                problems.append("PCB 封装读回数量不符")
            if placement.get("outside"):
                problems.append(f"PCB 封装越界: {placement['outside']}")
            if placement.get("overlaps"):
                problems.append(f"PCB 封装重叠: {placement['overlaps']}")
            warnings.append("PCB 仅验收布局草稿，尚需布线、铜皮与最终 DRC。")
        else:
            if pdrc.get("count", -1) != 0:
                problems.append(f"PCB DRC 未清零：{pdrc.get('count')} 条 "
                                f"{json.dumps(pdrc.get('byType') or {}, ensure_ascii=False)}")
            routing = pcb.get("routing") or {}
            if routing.get("successNetsCount", 0) < routing.get("totalNetsCount", 0):
                failed = routing.get("failedNets") or []
                problems.append(
                    f"自动布线未完成：成功 {routing.get('successNetsCount', 0)} 条 / "
                    f"共 {routing.get('totalNetsCount', 0)} 条，失败网络 {', '.join(failed) or '未知'}"
                )

    # 网表核对：同一网络可能由多段导线拼成，要按网络聚合期望引脚
    nets = result_nets(result)
    expected_nets = {}
    for w in design.get("wires", []):
        expected_nets.setdefault(w["net"], set()).update(
            tuple(p.split(".", 1)) for p in w["pins"]
        )
    if design.get("wiringStyle") == "pin-labels":
        actual_parts = {part.get("designator"): part for part in result.get("components", [])}
        if set(actual_parts) != {part["designator"] for part in design["components"]}:
            problems.append("器件位號讀回不匹配")
        for part in design["components"]:
            ref = part["designator"]
            actual = actual_parts.get(ref, {})
            device = part.get("libraryDevice")
            if device:
                if actual.get("name") != device["name"] or actual.get("getErr"):
                    problems.append(f"器件 {ref} 庫型號讀回不匹配")
            elif actual.get("lcsc") != part["lcsc"]:
                problems.append(f"器件 {ref} LCSC 編號讀回不匹配")
        extra_nets = sorted(set(nets) - set(expected_nets))
        if extra_nets:
            problems.append("网表包含未声明网络：" + ", ".join(extra_nets))
    flags_mode = design.get("powerFlags") is True
    # 局部重画只核对"这一块还在不在同一个网里"：同一网络上别的器件的脚本来就该在，
    # 那不算多出来（拿整页网表做全集比对，会把每次局部改都判成失败）。
    partial = (design.get("reuse") or {}).get("mode") == "partial"
    for name, expected in expected_nets.items():
        if name not in nets:
            # 挂了电源/地符号、且这个网只有一个脚时，网表不列它是正常的
            if flags_mode and len(expected) < 2:
                warnings.append(f"网络 {name} 只有一个引脚，已用符号标注，网表未列出")
                continue
            problems.append(f"网表缺少网络 {name}")
            continue
        actual = set(nets[name])
        if expected != actual:
            if partial and expected < actual:
                continue
            missing = expected - actual
            extra = actual - expected
            detail = []
            if missing:
                detail.append("缺失 " + ", ".join(sorted(".".join(x) for x in missing)))
            if extra:
                detail.append("多出 " + ", ".join(sorted(".".join(x) for x in extra)))
            problems.append(f"网络 {name} 引脚不匹配：" + "；".join(detail))

    # 自动布线自检：零交叉/零重叠/零压脚是硬判据，出问题必须 FAIL，不能靠肉眼看
    router = result.get("router") or {}
    if router:
        for v in (router.get("violations") or [])[:6]:
            problems.append(f"自动布线违规：{v}")
        for p2 in (router.get("problems") or [])[:6]:
            problems.append(f"自动布线未接通：{p2}")

    ov = result.get("overlaps") or {}
    if ov.get("error"):
        warnings.append(f"器件重叠检查未取到结果：{ov.get('error')}")
    else:
        for o in (ov.get("overlaps") or [])[:5]:
            problems.append(f"原理图器件重叠：{json.dumps(o, ensure_ascii=False)}")
        if ov.get("uncheckedComponents"):
            warnings.append(f"有 {len(ov['uncheckedComponents'])} 个器件未取得包围盒，重叠检查不完整")

    for f in result.get("flags") or []:
        if not f.get("ok"):
            problems.append(f"电源符号放置失败：{f.get('ref')} / {f.get('net')} → {f.get('err')}")
    for lb in result.get("labels") or []:
        if not lb.get("ok"):
            problems.append(f"网络标签放置失败：{lb.get('ref')} / {lb.get('net')} → {lb.get('err')}")

    # 人工画法判据：导线不穿器件本体、符号不与导线共线
    for v in (result.get("layoutViolations") or [])[:8]:
        problems.append(f"画法违规：{v}")

    artifacts = result.get("artifacts") or {}
    # 只看原理图时（skipPcb）不做工艺文件判定
    if design.get("skipPcb") is not True:
        required_artifacts = [("bom", "BOM"), ("pickplace", "坐标文件")]
        if not design.get("pcbPlacement"):
            required_artifacts.append(("gerber", "Gerber"))
        for key, label in required_artifacts:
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


# ---------------------------------------------------------------- 约束账本

def build_ledger(design, result):
    """把本次生成的实际状态固化成账本：身份键、坐标、网络归属。"""
    comps = []
    library_devices = {part["designator"]: part["libraryDevice"] for part in design["components"]
                       if "libraryDevice" in part}
    for c in result.get("components") or []:
        component = {
            "designator": c.get("designator"),
            "lcsc": c.get("lcsc"),
            "name": c.get("name"),
            "uniqueId": c.get("uniqueId"),
            "primitiveId": c.get("primitiveId"),
            "x": c.get("x"),
            "y": c.get("y"),
        }
        if component["designator"] in library_devices:
            component["libraryDevice"] = library_devices[component["designator"]]
        comps.append(component)
    nets = result_nets(result)
    return {
        "schema": 1,
        "title": design.get("title"),
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "components": comps,
        "nets": {name: [[d, p] for d, p in pins] for name, pins in nets.items()},
        "drcCount": (result.get("drc") or {}).get("count"),
        "board": {
            "frameRect": (result.get("pcb") or {}).get("frameRect"),
        },
    }


def _unlocked(design, key):
    return set((design.get("revise") or {}).get(key) or [])


def check_lock_before(lock, design):
    """改版动手前：确认锁定项没被需求单悄悄改掉，避免"改版"变成"重画"。"""
    problems = []
    by_des = {c.get("designator"): c for c in design.get("components") or []}
    free = _unlocked(design, "unlockComponents")

    for lc in lock.get("components") or []:
        d = lc.get("designator")
        if d in free:
            continue
        c = by_des.get(d)
        if c is None:
            problems.append(f"锁定器件 {d} 在改版需求单里缺失（不允许删除锁定器件）")
            continue
        old_device = lc.get("libraryDevice") or lc.get("lcsc")
        new_device = c.get("libraryDevice") or c.get("lcsc")
        if new_device != old_device:
            problems.append(f"锁定器件 {d} 型号被改：{old_device} -> {new_device}")
        for axis in ("x", "y"):
            if lc.get(axis) is not None and c.get(axis) != lc.get(axis):
                problems.append(
                    f"锁定器件 {d} 坐标 {axis} 被改：{lc.get(axis)} -> {c.get(axis)}"
                )
    return problems


def verify_lock_after(lock, result):
    """改版完成后：锁定区域的每一项都必须与账本逐字一致。"""
    problems = []
    new = {c.get("designator"): c for c in result.get("components") or []}
    for lc in lock.get("components") or []:
        d = lc.get("designator")
        c = new.get(d)
        if not c:
            problems.append(f"锁定器件 {d} 生成后消失")
            continue
        if lc.get("uniqueId") and c.get("uniqueId") != lc.get("uniqueId"):
            problems.append(
                f"锁定器件 {d} 身份键变化：{lc.get('uniqueId')} -> {c.get('uniqueId')}"
                "（说明走了删旧建新，PCB 关联会断）"
            )
        if lc.get("libraryDevice") and c.get("name") != lc["libraryDevice"]["name"]:
            problems.append(f"锁定器件 {d} 库型号变化：{lc['libraryDevice']['name']} -> {c.get('name')}")
        elif not lc.get("libraryDevice") and c.get("lcsc") != lc.get("lcsc"):
            problems.append(f"锁定器件 {d} 型号变化：{lc.get('lcsc')} -> {c.get('lcsc')}")
        if (c.get("x"), c.get("y")) != (lc.get("x"), lc.get("y")):
            problems.append(
                f"锁定器件 {d} 坐标变化：({lc.get('x')},{lc.get('y')}) -> "
                f"({c.get('x')},{c.get('y')})"
            )

    nets = result_nets(result)
    free_nets = set((lock.get("_unlockNets") or []))
    for name, pins in (lock.get("nets") or {}).items():
        if name in free_nets:
            continue
        want = {(d, p) for d, p in pins}
        got = set(nets.get(name) or [])
        if want != got:
            detail = []
            missing = want - got
            extra = got - want
            if missing:
                detail.append("缺失 " + ", ".join(f"{d}-{p}" for d, p in sorted(missing)))
            if extra:
                detail.append("多出 " + ", ".join(f"{d}-{p}" for d, p in sorted(extra)))
            problems.append(f"锁定网络 {name} 引脚集合变化：" + "；".join(detail))
    return problems


def diff_ledgers(lock, new):
    """给改版报告用：列出哪块被动过、哪块没动。"""
    old_c = {c["designator"]: c for c in lock.get("components") or []}
    new_c = {c["designator"]: c for c in new.get("components") or []}
    kept, changed, added = [], [], []
    for d, c in new_c.items():
        if d not in old_c:
            added.append(c)
        elif c.get("libraryDevice") == old_c[d].get("libraryDevice") and (
                c.get("uniqueId"), c.get("lcsc"), c.get("x"), c.get("y")) == (
                old_c[d].get("uniqueId"), old_c[d].get("lcsc"),
                old_c[d].get("x"), old_c[d].get("y")):
            kept.append(c)
        else:
            changed.append((old_c[d], c))

    old_n = lock.get("nets") or {}
    new_n = new.get("nets") or {}
    same_nets, new_nets, gone_nets = [], [], []
    for name, pins in new_n.items():
        if name not in old_n:
            new_nets.append(name)
        elif sorted(map(tuple, old_n[name])) == sorted(map(tuple, pins)):
            same_nets.append(name)
        else:
            new_nets.append(name)
    for name in old_n:
        if name not in new_n:
            gone_nets.append(name)
    return {"kept": kept, "changed": changed, "added": added,
            "sameNets": same_nets, "newNets": new_nets, "goneNets": gone_nets}


def main():
    ap = argparse.ArgumentParser(description="从需求单生成嘉立创EDA工程")
    ap.add_argument("--design", required=True, help="需求单 JSON 路径")
    ap.add_argument("--report", help="把完整结果写入该 JSON 文件")
    ap.add_argument("--preview", help="把原理圖的 EDA 預覽另存為 PNG")
    ap.add_argument("--brief", action="store_true", help="省略终端中的逐器件和逐网清单")
    ap.add_argument("--schematic-only", action="store_true",
                    help="完成原理图、网表和原理图 DRC 后结束")
    ap.add_argument("--out-dir", help="制造文件输出目录，默认与报告同目录")
    ap.add_argument("--keep-session", action="store_true", help="保留会话便于排查")
    ap.add_argument("--prefix", default=DEFAULT_PREFIX,
                    help=f"工程名前缀，默认 {DEFAULT_PREFIX}")
    ap.add_argument("--ledger", help="把本次生成状态写成约束账本 JSON")
    ap.add_argument("--lock", help="按给定账本做锁定校验（改版用）")
    ap.add_argument("--into",
                    help="在已有工程里改，不要新建（工程名，或 latest 取最新的）")
    ap.add_argument("--redraw",
                    help="配合 --into：只重画这些位号，逗号分隔（其余图元零改动）")
    ap.add_argument("--new", action="store_true",
                    help="同名工程已存在时也强制新建一版（默认拒绝，避免 auto-2/3/4 一路涨）")
    ap.add_argument("--allow-gui", dest="allow_gui", action="store_true",
                    help="容許其他已識別工程的 GUI 視窗；目標工程仍須關閉")
    ap.add_argument("--full", action="store_true",
                    help="--into 时允许整页重画（默认禁止：用户指哪只能改哪，整页重来要显式声明）")
    args = ap.parse_args()
    if args.preview:
        preview_path = os.path.normcase(os.path.realpath(args.preview))
        other_paths = {os.path.normcase(os.path.realpath(path))
                       for path in (args.design, args.report, args.ledger) if path}
        if not args.preview.lower().endswith(".png") or preview_path in other_paths:
            ap.error("--preview 須指定獨立的 PNG 檔案")

    # 先校验需求单：毫秒级失败，不必等环境检查，也不留下半成品工程
    try:
        design = load_design(args.design)
    except Exception as exc:
        print(f"\n需求单有误: {exc}")
        return 2
    if args.schematic_only:
        design["skipPcb"] = True

    lock = None
    if args.lock:
        with open(args.lock, encoding="utf-8") as f:
            lock = json.load(f)
        lock["_unlockNets"] = sorted(_unlocked(design, "unlockNets"))
        lock_problems = check_lock_before(lock, design)
        if lock_problems:
            print("\n=== 判定: FAIL ===")
            print("改版需求单违反了锁定约束，未开始生成：")
            for p in lock_problems:
                print(f"  - {p}")
            return 1
        print(f"锁定校验通过：{len(lock.get('components') or [])} 个器件 / "
              f"{len(lock.get('nets') or {})} 个网络未越权")

    # ---- 在已有工程里改 vs 新建工程
    redraw = [s for s in (args.redraw or "").replace(";", ",").split(",") if s.strip()]
    reuse = (args.into or "").strip()
    if reuse.lower() == "latest":
        reuse = latest_project(args.prefix)
        if not reuse:
            print("\n没有找到可复用的工程（前缀 %s）" % args.prefix)
            return 2
    elif reuse.lower() == "auto":
        # auto：同名工程在就改它，没有才新建。用例脚本和日常改图都用这个，永远不会多出一版。
        stem = f"{args.prefix}-{design.get('title')}" if args.prefix else design.get("title")
        if not os.path.exists(os.path.join(project_root(), stem, stem + ".eprj3")):
            print(f"找不到已有工程: {stem}")
            return 2
        reuse = stem

    if reuse:
        if design.get("schematicBlocks") and args.full:
            print("已有图页的分区框与说明需原地编辑，避免重复绘制。")
            return 2
        if design.get("pcbPlacement") and not redraw and design.get("skipPcb") is not True:
            print("已有工程的 PCB 布局需用单独的修改流程，避免重复生成板框。")
            return 2
        design["title"] = reuse
        if redraw and design.get("wiringStyle") == "pin-labels":
            print("pin-labels 设计的局部属性修改请使用 revise_inplace.py。")
            return 2
        if redraw:
            design = subset_design(design, redraw)
            design["reuse"] = {"mode": "partial", "redraw": redraw}
        elif not args.full:
            # 用户说"改这里"，就只能改这里。整页重画会把没提的地方一起重排，
            # 即使看起来更好，也是越权——必须显式 --full 才允许。
            print("\n拒绝整页重画：--into 没带 --redraw。")
            print("  用户指哪改哪 : --redraw C3        （只重画点名的位号，块外零改动）")
            print("  真要先整体重来: 加 --full         （请先跟用户确认）")
            return 2
        else:
            design["reuse"] = {"mode": "wipe"}
    else:
        if redraw:
            print("\n--redraw 必须和 --into 一起用（不然没有可改的工程）")
            return 2
        wanted = design.get("title")
        stem = f"{args.prefix}-{wanted}" if args.prefix else wanted
        # 同名工程已经在，就别再悄悄新建一版：以前每轮都 createProject，
        # 结果 auto-2 一路涨到 auto-42，用户打开的还是旧工程，看不到任何修改。
        if not args.new and os.path.exists(os.path.join(project_root(), stem)):
            print(f"\n工程「{stem}」已经存在。要改它，请用 --into（不会新建）：")
            print(f"  整页重画、工程不变: python gen.py --design {args.design} --into {stem}")
            print(f"  只重画一小块      : python gen.py --design {args.design} --into {stem} --redraw C3")
            print(f"  自动化用法        : --into auto（仅复用同名工程）")
            print(f"  确实要另开一版    : 加 --new")
            return 2
        design["title"] = unique_title(design, args.prefix)
        if design["title"] != stem:
            print(f"\n工程名「{stem}」已存在，本次使用「{design['title']}」")

    root = project_root()
    proj_dir = os.path.join(root, design["title"])
    proj_path = os.path.join(proj_dir, design["title"] + ".eprj3")

    if reuse:
        if not os.path.exists(proj_path):
            print(f"\n找不到工程: {proj_path}")
            return 2
        print(f"在已有工程里改: {design['title']}")
        print(f"  模式: {'局部重画 ' + ','.join(redraw) if redraw else '整页重画（工程不变）'}")

    ok, _ = preflight.check(require_endpoint=False)
    if not ok:
        print("\n环境不满足，已终止。")
        return 2
    try:
        sessions = lceda_cli.list_sessions()
    except (lceda_cli.CliError, subprocess.TimeoutExpired) as exc:
        if count_gui_instances():
            print(f"無法確認活動 EDA 工作階段：{exc}")
            return 2
        sessions = []
    blocker = session_blocker(proj_path, sessions, args.allow_gui)
    if blocker:
        print(blocker)
        return 2

    session = None
    session2 = None
    if not reuse:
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

    # 失败也不能把图写成半成品：生成前备份，生成失败就原样还原。
    # （实测：无头会话在 close 时会冲刷未保存内容，所以"报错但仍写盘"是真实发生过的）
    sch_file = os.path.join(proj_dir, "sch", "Schematic1", "P1.esch2")
    guard_dir = os.path.abspath(os.path.join(HERE, "..", "..", ".tmp"))
    backup = None
    if reuse and os.path.exists(sch_file):
        os.makedirs(guard_dir, exist_ok=True)
        backup = os.path.join(guard_dir, "guard_before_build.esch2")
        shutil.copy2(sch_file, backup)
        print(f"已备份图纸: {backup}")

    fail_msg = None
    result = None
    try:
        session2 = lceda_cli.open_session(path=proj_path, headless=True)
        result = run_stage(BUILD_TEMPLATE, design, session2, timeout=1500)
    except Exception as exc:
        fail_msg = str(exc)
    finally:
        if session2 and not args.keep_session:
            try:
                lceda_cli.close_session(session2, required=True)
            except Exception as exc:
                print(f"无法确认会话已关闭: {exc}")
                if backup:
                    print(f"请关闭该会话后使用备份还原: {backup}")
                return 3

    # 必须在会话关闭之后再还原：会话 close 会把内存里的半成品冲刷到磁盘，
    # 先还原再关闭 = 白还原（实测 741996 B 被 757397 B 覆盖）。
    if fail_msg is not None:
        print(f"\n生成失败: {fail_msg}")
        if backup and os.path.exists(backup) and not args.keep_session:
            shutil.copy2(backup, sch_file)
            print(f"已自动还原图纸（改前版本 {os.path.getsize(backup)} B）")
        return 3

    out_dir = args.out_dir or (os.path.dirname(os.path.abspath(args.report)) if args.report else proj_dir)
    artifact_dir = os.path.join(out_dir, "artifacts")
    written = write_artifacts(result, artifact_dir)

    problems, warnings = verify(design, result)
    if result.get("saveErr"):
        problems.append(f"图纸保存失败: {result['saveErr']}")
    if lock is not None:
        problems.extend(verify_lock_after(lock, result))

    if os.path.isfile(sch_file):
        try:
            validation = lceda_cli.validate_source(sch_file)
            result["formatValidation"] = validation
            if not validation.get("ok"):
                problems.append(f"图纸格式校验失败: {validation.get('problems') or validation.get('error')}")
        except (lceda_cli.CliError, subprocess.TimeoutExpired) as exc:
            problems.append(f"图纸格式校验无法完成: {exc}")
    elif reuse:
        problems.append(f"找不到已保存图纸: {sch_file}")

    if problems and backup and not args.keep_session:
        shutil.copy2(backup, sch_file)
        print(f"已还原未通过判定的图纸: {backup}")

    if args.preview and not problems:
        try:
            image = base64.b64decode(result.get("renderB64") or "", validate=True)
            if not image.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("EDA 未回傳 PNG")
            os.makedirs(os.path.dirname(os.path.abspath(args.preview)), exist_ok=True)
            with open(args.preview, "wb") as file:
                file.write(image)
            print(f"原理圖預覽已輸出：{args.preview}")
        except (OSError, ValueError) as exc:
            problems.append(f"圖紙已生成，PNG 預覽未輸出：{exc}")

    print("\n=== 生成结果 ===")
    print(f"工程名  : {design['title']}")
    print(f"工程路径: {proj_path if os.path.exists(proj_path) else '（未在默认位置找到）'}")
    print(f"板子    : {result.get('boardName')}")
    print(f"原理图  : {result.get('schematicName')} / {result.get('pageName')}")
    if design.get("skipPcb") is True:
        print("交付阶段: 原理图")
    else:
        print(f"PCB     : {result.get('pcbName')}")

    print_wiring_summary(result, brief=args.brief)

    drc = result.get("drc") or {}
    pcb = result.get("pcb") or {}
    if design.get("skipPcb") is True:
        print(f"DRC     : 原理图 {drc.get('count')} 条")
    else:
        pdrc = pcb.get("drc") or {}
        routing = pcb.get("routing") or {}
        print(f"DRC     : 原理图 {drc.get('count')} 条 / PCB {pdrc.get('count')} 条")
        frame = pcb.get("frameRect") or []
        span = "未知"
        if len(frame) == 4:
            span = f"{frame[2] - frame[0]:.1f} x {frame[3] - frame[1]:.1f} mm"
        print(f"PCB     : 导入 {pcb.get('imported')} / 布线 {routing.get('successNetsCount')}"
              f" of {routing.get('totalNetsCount')} / 板框 {span}")

    flags = result.get("flags") or []
    labels = result.get("labels") or []
    if flags or labels:
        print(f"电源符号: {len(flags)} 个（{sum(1 for f in flags if f.get('ok'))} 个成功） / "
              f"网络标签: {len(labels)} 个（{sum(1 for f in labels if f.get('ok'))} 个成功）")
    router = result.get("router") or {}
    if router:
        st = router.get("stats") or {}
        print(f"自动布线: {st.get('routed')} 段 / 总长 {st.get('totalLength')} / "
              f"拐点 {st.get('bends')} / 自检违规 {st.get('violations')}")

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

    ledger = build_ledger(design, result)
    if args.ledger:
        os.makedirs(os.path.dirname(os.path.abspath(args.ledger)) or ".", exist_ok=True)
        with open(args.ledger, "w", encoding="utf-8") as f:
            json.dump(ledger, f, ensure_ascii=False, indent=2)
        print(f"账本已写入: {args.ledger}")

    if lock is not None:
        d = diff_ledgers(lock, ledger)
        print("\n=== 改版变更清单 ===")
        print(f"  保持原样 : {len(d['kept'])} 个器件  "
              f"({', '.join(c['designator'] for c in d['kept']) or '无'})")
        print(f"  新增     : {len(d['added'])} 个器件  "
              f"({', '.join(c['designator'] for c in d['added']) or '无'})")
        print(f"  被改动   : {len(d['changed'])} 个器件  "
              f"({', '.join(c['designator'] for _, c in d['changed']) or '无'})")
        print(f"  网络未变 : {', '.join(d['sameNets']) or '无'}")
        print(f"  网络新增 : {', '.join(d['newNets']) or '无'}")
        if d["goneNets"]:
            print(f"  网络消失 : {', '.join(d['goneNets'])}")

    if args.report:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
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
