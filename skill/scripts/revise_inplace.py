"""在原地改已有原理图：读全图 -> 按修改单改图元 -> save -> 重开核验。

为什么要有这个脚本：生成器只负责"从零画一块板"，而真实迭代是"你指出图上某处不对，
我在同一张图上改"。以前每轮都新建工程（preston-...-auto-3/4/5...），工程 UUID 变、
账本对不上，也不是评委说的"在一个工程里修改"。

实测结论（2026-12-06）：`SCH_Document.save()` 在无头会话下**确实会落盘**，
但文档自己声明"可能返回 true 而未真正落盘"，所以本脚本从不相信返回值，
只认两件事：① 关会话后 .esch2 的 md5 变了；② 重开会话后读到的是新值。

用法:
    # 看当前图里有什么（只读，不改）
    python revise_inplace.py --name preston-stm32f103rct6-minsys-auto-33 --list

    # 按修改单改（同一工程原地改）
    python revise_inplace.py --name preston-... --patch fix.json --render out.png

    # 直接给 ops
    python revise_inplace.py --name preston-... --ops '[{"op":"shift","designator":"R1","dx":40}]'

修改单格式:
    {"ops": [
      {"op": "move",   "designator": "R1", "x": 605, "y": 600},
      {"op": "shift",  "designator": "C3", "dx": 0, "dy": -60},
      {"op": "rotate", "designator": "C3", "rotation": 180},
      {"op": "remove_component", "designator": "C4"},
      {"op": "add_component", "designator": "C5", "lcsc": "C14663", "x": 400, "y": 300, "rotation": 90},
      {"op": "add_wire", "net": "GND", "line": [545, 275, 545, 240]},
      {"op": "remove_wire", "net": "GND", "line": [545, 275, 545, 240]},
      {"op": "add_label", "net": "+3V3", "x": 675, "y": 215, "rotation": 90},
      {"op": "add_flag", "type": "Ground", "net": "GND", "x": 545, "y": 240, "rotation": 270},
      {"op": "remove_flag", "net": "GND", "x": 545, "y": 240}
    ]}

退出码: 0 通过 / 1 判定失败 / 2 环境或入参问题 / 3 会话执行失败

坐标注意：原理图坐标为整数单位，**+y 朝上**。
"""

import argparse
import base64
import glob
import hashlib
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lceda_cli
import preflight
from gen import parse_netlist

TEMPLATE = os.path.join(HERE, "js", "revise_inplace.js.tmpl")

OPS_TOUCHING_WIRES = ("add_wire", "remove_wire")
OPS_TOUCHING_FLAGS = ("add_flag", "remove_flag")
OPS_TOUCHING_LABELS = ("add_label", "remove_label")


def project_root():
    return os.path.join(os.path.expanduser("~"), "Documents", "LCEDA-Pro", "projects")


def resolve_project(name=None, path=None):
    if path:
        return os.path.abspath(path)
    if not name:
        return None
    proj_dir = os.path.join(project_root(), name)
    eprj = glob.glob(os.path.join(proj_dir, "*.eprj3"))
    return eprj[0] if eprj else None


def sch_file(proj_path):
    files = glob.glob(os.path.join(os.path.dirname(proj_path), "sch", "*", "P*.esch2"))
    return files[0] if files else None


def digest(path):
    if not path or not os.path.exists(path):
        return None
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def render_js(payload):
    with open(TEMPLATE, encoding="utf-8") as f:
        return f.read().replace("__PATCH_JSON__", json.dumps(payload, ensure_ascii=False))


def invoke(session, payload, timeout=600):
    fd, path = tempfile.mkstemp(suffix=".js", prefix="revise_")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(render_js(payload))
        return lceda_cli.invoke(session, path, timeout=timeout)
    finally:
        os.unlink(path)


# ---------------- 快照与比对 ----------------

def index_comps(snap):
    return {c["designator"]: c for c in (snap.get("components") or [])}


def wire_key(w):
    return (w.get("net") or "", tuple(w.get("line") or []))


def straight_wire_key(line):
    return tuple(sorted((tuple(line[:2]), tuple(line[2:])))) if len(line) == 4 else ()


def el_key(e):
    return (e.get("net") or "", round(float(e.get("x") or 0), 2), round(float(e.get("y") or 0), 2))


def verify_touched(ops, after):
    """逐条核对修改意图是否真的落在图上。"""
    comps = index_comps(after)
    wires = [(w.get("net") or "", tuple(w.get("line") or [])) for w in (after.get("wires") or [])]
    wires_by_id = {w["primitiveId"]: w for w in after.get("wires") or []}
    flags = [el_key(f) for f in (after.get("flags") or [])]
    labels = [el_key(l) for l in (after.get("labels") or [])]
    problems, notes = [], []

    def near(a, b, tol=0.51):
        return a is not None and b is not None and abs(float(a) - float(b)) < tol

    for rec in ops:
        if not rec.get("ok"):
            problems.append(f"第 {rec.get('index')} 条 ({rec.get('op')}) 执行失败：{rec.get('detail')}")
            continue
        op = rec.get("op")
        d = rec.get("detail") or {}

        if op in ("move", "shift"):
            c = comps.get(d.get("designator"))
            if not c:
                problems.append(f"{d.get('designator')} 改后不见了")
            elif not (near(c["x"], d["to"][0]) and near(c["y"], d["to"][1])):
                problems.append(f"{d['designator']} 期望落在 {d['to']}，实际 {c['x']},{c['y']}")

        elif op == "rotate":
            c = comps.get(d.get("designator"))
            if not c or (c.get("rotation") or 0) % 360 != (d["to"] or 0) % 360:
                problems.append(f"{d.get('designator')} 期望旋转 {d['to']}，实际 {c and c.get('rotation')}")

        elif op in ("move_label", "move_flag"):
            pool = (after.get("labels") if op == "move_label" else after.get("flags")) or []
            if op == "move_label" and d.get("wireId"):
                okp = any(e["primitiveId"] == d["primitiveId"] and e.get("wireId") == d["wireId"]
                          and e["net"] == d["net"] and [e["x"], e["y"]] == d["to"]
                          and e["rotation"] == d["rotation"] for e in pool)
            else:
                okp = any(e.get("net") == d.get("net") and near(e.get("x"), d["to"][0])
                          and near(e.get("y"), d["to"][1]) for e in pool)
            if not okp:
                problems.append(f"{op} 未生效：{d.get('net')} 期望 {d['to']}")
            else:
                notes.append(f"挪动 {d.get('net')} {d.get('from')} -> {d['to']}")

        elif op == "remove_component":
            if d.get("designator") in comps:
                problems.append(f"{d.get('designator')} 应当已删除，但仍存在")

        elif op == "add_component":
            c = comps.get(d.get("designator"))
            if not c:
                problems.append(f"{d.get('designator')} 未出现在图上")
            else:
                notes.append(f"新增 {d['designator']} @ {c['x']},{c['y']}")

        elif op == "add_wire":
            if (d.get("net"), tuple(d.get("line") or [])) not in wires:
                problems.append(f"新增导线未在图上找到：{d.get('net')} {d.get('line')}")
            else:
                notes.append(f"新增导线 {d.get('net')} {d.get('line')}")

        elif op == "resize_wire":
            wire = wires_by_id.get(d["resultId"])
            if d.get("segments"):
                expected_shape = sorted(straight_wire_key(line) for line in d["segments"])
                actual_shape = sorted(straight_wire_key(line) for line in (wire or {}).get("segments", []))
            else:
                expected_shape = straight_wire_key(d["line"])
                actual_shape = straight_wire_key((wire or {}).get("line", []))
            if not wire or wire.get("net") != d["net"] or actual_shape != expected_shape:
                problems.append(f"導線 {d['net']} 重開後的端點或分支不符")
            expected = d["label"]
            actual = next((label for label in after.get("labels") or []
                           if label["primitiveId"] == expected["primitiveId"]), None)
            if (not actual or actual.get("wireId") != d["resultId"] or actual.get("net") != d["net"]
                    or [actual["x"], actual["y"]] != expected["point"]
                    or actual["rotation"] != expected["rotation"]
                    or (expected.get("visible") is True and actual.get("visible") is not True)):
                problems.append(f"導線 {d['net']} 重開後的網標位置或顯示不符")

        elif op == "remove_wire":
            if (d.get("net"), tuple(d.get("line") or [])) in wires:
                problems.append(f"导线应当已删除，但仍存在：{d.get('net')} {d.get('line')}")

        elif op == "add_label":
            if not any(n == d.get("net") and near(x, d.get("x")) and near(y, d.get("y")) for n, x, y in labels):
                problems.append(f"网络标签未找到：{d.get('net')} @ {d.get('x')},{d.get('y')}")
            else:
                notes.append(f"新增标签 {d.get('net')} @ {d.get('x')},{d.get('y')}")

        elif op == "add_flag":
            if not any(n == d.get("net") and near(x, d.get("x")) and near(y, d.get("y")) for n, x, y in flags):
                problems.append(f"网络符号未找到：{d.get('net')} @ {d.get('x')},{d.get('y')}")
            else:
                notes.append(f"新增符号 {d.get('type')} {d.get('net')} @ {d.get('x')},{d.get('y')}")

    return problems, notes


def verify_untouched(ops, before, after, results=()):
    """没有被点名的图元必须一动不动，这是"只改我说的那处"的硬判据。"""
    problems = []

    touched_comp = {o["designator"] for o in ops
                    if o.get("op") in ("move", "shift", "rotate", "mirror", "remove_component", "add_component")
                    and o.get("designator")}

    b, a = index_comps(before), index_comps(after)
    for des, c in b.items():
        if des in touched_comp:
            continue
        n = a.get(des)
        if not n:
            problems.append(f"未点名的器件 {des} 消失了")
        elif (abs(n["x"] - c["x"]) > 0.51 or abs(n["y"] - c["y"]) > 0.51
              or (n.get("rotation") or 0) != (c.get("rotation") or 0)
              or bool(n.get("mirror")) != bool(c.get("mirror"))):
            problems.append(f"未点名的器件 {des} 被移动/旋转了："
                            f"{c['x']},{c['y']},rot{c.get('rotation')} -> {n['x']},{n['y']},rot{n.get('rotation')}")

    if not any(o.get("op") in OPS_TOUCHING_WIRES for o in ops):
        resized = {op["primitiveId"] for op in ops if op.get("op") == "resize_wire"}
        replacements = {r["detail"]["resultId"] for r in results
                        if r.get("op") == "resize_wire" and r.get("ok")}
        def compare_wires(snapshot, skipped):
            return sorted((w.get("primitiveId") if resized else "", wire_key(w))
                          for w in snapshot.get("wires") or [] if w.get("primitiveId") not in skipped)

        bw = compare_wires(before, resized)
        aw = compare_wires(after, replacements)
        if bw != aw:
            problems.append(f"未点名导线却发生变化：改前 {len(bw)} 条 / 改后 {len(aw)} 条")

    def unchanged_points(kind, operation):
        moved = {
            r["detail"]["primitiveId"] for r in results
            if r.get("ok") and r.get("op") == operation
            and (r.get("detail") or {}).get("primitiveId")
        }
        if operation == "move_label":
            for record in results:
                if record.get("ok") and record.get("op") == "resize_wire":
                    detail = record["detail"]
                    moved.update((detail["oldLabelId"], detail["label"]["primitiveId"]))
        def points(snapshot):
            return sorted((el_key(e), e.get("primitiveId"), e.get("rotation", 0))
                          for e in snapshot.get(kind) or [] if e.get("primitiveId") not in moved)
        return points(before) == points(after)

    if not any(o.get("op") in OPS_TOUCHING_FLAGS for o in ops):
        if not unchanged_points("flags", "move_flag"):
            problems.append(f"未点名网络符号却发生变化：改前 {len(before.get('flags') or [])} 个 / 改后 {len(after.get('flags') or [])} 个")

    # 导线自带一份 net 标签（EDA 会为导线组生成 NET 属性），换线必然引起标签增减。
    # 所以只要本次动了导线，就不拿标签集合当"未授权改动"的证据，
    # 网络本身是否安全交给第 4 条（网表比对）。
    touched_wires = any(o.get("op") in OPS_TOUCHING_WIRES for o in ops)
    if not touched_wires and not any(o.get("op") in OPS_TOUCHING_LABELS for o in ops):
        if not unchanged_points("labels", "move_label"):
            problems.append(f"未点名网络标签却发生变化：改前 {len(before.get('labels') or [])} 个 / 改后 {len(after.get('labels') or [])} 个")

    return problems


def parse_nets(text):
    """把 Protel2 网表读成 {net: sorted(pins)}，忽略空白与注释。"""
    nets, cur, inside = {}, None, False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line == "(":
            inside = True
            continue
        if line == ")":
            inside = False
            cur = None
            continue
        if not inside:
            continue
        if cur is None:
            cur = line.strip()
            nets[cur] = []
        else:
            nets[cur].append(line)
    return {k: sorted(v) for k, v in nets.items()}


def canon(snap):
    """给快照算一个可比较的规范化串，用来判断"这次到底有没有真的改动"。"""
    comps = sorted((c.get("designator"), round(float(c.get("x") or 0), 2), round(float(c.get("y") or 0), 2),
                    int(c.get("rotation") or 0), bool(c.get("mirror")))
                   for c in (snap.get("components") or []))
    wires = sorted(wire_key(w) for w in (snap.get("wires") or []))
    flags = sorted(el_key(f) for f in (snap.get("flags") or []))
    labels = sorted(el_key(l) for l in (snap.get("labels") or []))
    return (comps, wires, flags, labels)


def summarize(snap):
    comps = snap.get("components") or []
    return {
        "components": len(comps),
        "wires": len(snap.get("wires") or []),
        "flags": len(snap.get("flags") or []),
        "labels": len(snap.get("labels") or []),
    }


def replace_schematic(source, target, expected_current, expected_replacement):
    fd, staged = tempfile.mkstemp(prefix=".wish-restore-", dir=os.path.dirname(target))
    os.close(fd)
    try:
        shutil.copyfile(source, staged)
        if digest(staged) != expected_replacement or digest(target) != expected_current:
            raise ValueError("圖頁或備份已更新，取消撤銷。")
        os.replace(staged, target)
    finally:
        if os.path.exists(staged):
            os.unlink(staged)


def restore_review_snapshot(args, proj, source, current_backup, current_digest, snapshot, expected_netlist, payload):
    target_digest = snapshot["digest"]
    try:
        replace_schematic(snapshot["path"], source, current_digest, target_digest)
    except (ValueError, OSError) as exc:
        print(f"無法回復圖頁：{exc}")
        return 2

    session = None
    try:
        session = lceda_cli.open_session(path=proj, headless=True)
        result = invoke(session, {**payload, "dryRun": True}, timeout=args.timeout)
        actual = {name: sorted(f"{ref}-{pin}" for ref, pin in pins)
                  for name, pins in parse_netlist(result.get("netlistAfter") or "").items()}
        if result.get("error") or not result.get("before") or actual != expected_netlist:
            raise ValueError("重開後的網表與原圖不一致。")
        if args.zoom_out and result.get("zoomB64"):
            with open(args.zoom_out, "wb") as output:
                output.write(base64.b64decode(result["zoomB64"]))
    except Exception as exc:
        error = str(exc)
    else:
        error = None
    finally:
        if session:
            try:
                lceda_cli.close_session(session, required=True)
            except Exception as exc:
                print(f"無法確認驗收會話已關閉：{exc}。撤銷前的備份：{current_backup}")
                return 3

    if not error and digest(source) != target_digest:
        error = "重開後的圖頁與原始備份不一致。"
    if error:
        print(f"撤銷未通過驗收：{error}")
        try:
            replace_schematic(current_backup, source, target_digest, current_digest)
        except (OSError, ValueError) as exc:
            print(f"無法自動回到撤銷前：{exc}。備份：{current_backup}")
        return 1
    print(f"PASS：已回復原始圖頁，重開後核對 {len(actual)} 個網路。")
    return 0


def main():
    ap = argparse.ArgumentParser(description="原地改已有原理图（同一工程内修改）")
    ap.add_argument("--name", help="工程目录名（默认在 Documents/LCEDA-Pro/projects 下找）")
    ap.add_argument("--project", help=".eprj3 完整路径，优先于 --name")
    ap.add_argument("--patch", help="修改单 JSON 文件")
    ap.add_argument("--ops", help="直接给 ops JSON 数组")
    ap.add_argument("--list", action="store_true", help="只读：列出当前图上的器件/导线/符号/标签")
    ap.add_argument("--report", help="把修改前后快照写成 JSON")
    ap.add_argument("--render", help="改完渲染整页 PNG 到该路径")
    ap.add_argument("--zoom", help="局部放大区域 x1,y1,x2,y2（原理图坐标），配合 --zoom-out 输出") 
    ap.add_argument("--zoom-out", help="局部放大图的输出路径")
    ap.add_argument("--no-backup", action="store_true", help="不备份 .esch2（默认会备份）")
    ap.add_argument("--timeout", type=int, default=600)
    args = ap.parse_args()

    ok, info = preflight.check(require_endpoint=False)
    if not ok:
        print("环境不满足:", info)
        return 2

    proj = resolve_project(args.name, args.project)
    if not proj or not os.path.exists(proj):
        root = project_root()
        names = sorted(os.path.basename(p) for p in glob.glob(os.path.join(root, "*")) if os.path.isdir(p))
        print("找不到工程。可用工程：")
        for n in names[:20]:
            print("  -", n)
        return 2

    ops = []
    payload_meta = {}
    warnings_nets = []
    if args.patch:
        with open(args.patch, encoding="utf-8") as f:
            payload = json.load(f)
        payload_meta = payload
        ops = payload.get("ops") or []
    elif args.ops:
        ops = json.loads(args.ops)

    snapshot = payload_meta.get("restoreBackup")
    if not (args.list or ops or snapshot is not None):
        print("没有给出任何修改（--patch / --ops），也不在 --list 模式。")
        return 2

    ef = sch_file(proj)
    if not ef:
        print("工程里找不到 .esch2 源文件：", proj)
        return 2

    bdir = os.path.realpath(os.path.join(os.path.dirname(proj), ".wish-backup"))
    if snapshot is not None:
        if (not isinstance(snapshot, dict) or not isinstance(snapshot.get("path"), str)
                or not isinstance(snapshot.get("digest"), str)):
            print("缺少原始圖頁的備份資訊。")
            return 2
        backup = os.path.realpath(snapshot["path"])
        if (args.list or args.no_backup or ops or not payload_meta.get("expectedSourceDigest")
                or not isinstance(payload_meta.get("expectedNetlist"), dict)
                or os.path.dirname(backup) != bdir
                or not os.path.basename(backup).startswith(os.path.basename(ef) + ".")
                or not backup.endswith(".bak") or not os.path.isfile(backup)
                or len(glob.glob(os.path.join(os.path.dirname(proj), "sch", "**", "*.esch2"), recursive=True)) != 1):
            print("只能回復此單頁工程中經核對的備份。")
            return 2

    print(f"工程    : {os.path.basename(os.path.dirname(proj))}")
    print(f"源文件  : {ef}")

    if ops or snapshot:
        try:
            sessions = lceda_cli.list_sessions()
        except Exception as exc:
            print(f"无法确认目标工程是否已关闭: {exc}")
            return 2
        target = os.path.normcase(os.path.realpath(proj))
        matching = lceda_cli.matching_user_sessions(proj, sessions)
        if matching or any(
            item.get("status") == "alive" and item.get("path")
            and os.path.normcase(os.path.realpath(item["path"])) == target
            for item in sessions
        ):
            print("目标工程已有活动会话。请先保存并关闭该工程，再执行修改。")
            return 2

    before_hash = digest(ef)
    expected_digest = payload_meta.get("expectedSourceDigest")
    if expected_digest is not None and before_hash != expected_digest:
        print("圖頁已更新，請以最新報告重新開啟審查。")
        return 2

    bpath = None
    if not args.no_backup and (ops or snapshot):
        os.makedirs(bdir, exist_ok=True)
        fd, bpath = tempfile.mkstemp(prefix=f"{os.path.basename(ef)}.", suffix=".bak", dir=bdir)
        os.close(fd)
        shutil.copy2(ef, bpath)
        print(f"已备份  : {bpath}")

    def restore_backup():
        if bpath and digest(ef) != before_hash:
            shutil.copy2(bpath, ef)
            print(f"已从备份还原图纸: {bpath}")

    zoom = None
    if args.zoom:
        try:
            zoom = [float(v) for v in args.zoom.split(",")]
        except ValueError:
            print("--zoom 需要 x1,y1,x2,y2")
            return 2
    payload = {"ops": ops, "dryRun": bool(args.list and not ops), "render": bool(args.render)}
    if zoom:
        payload["zoomRegion"] = zoom
    if snapshot:
        payload["hideLabelWires"] = payload_meta.get("hideLabelWires", [])
        return restore_review_snapshot(args, proj, ef, bpath, before_hash, snapshot,
                                       payload_meta["expectedNetlist"], payload)
    if args.list:
        payload["render"] = True   # 只读模式也要出图，否则没法判断"现在长什么样"
        payload["pins"] = True     # 列出每个器件的引脚坐标，改线时不用靠猜
    session = None
    execution_error = None
    try:
        session = lceda_cli.open_session(path=proj, headless=True)
        result = invoke(session, payload, timeout=args.timeout)
    except Exception as exc:
        execution_error = exc
    finally:
        if session:
            try:
                lceda_cli.close_session(session, required=True)
            except Exception as exc:
                print(f"无法确认会话已关闭，暂不还原: {exc}；备份: {bpath}")
                return 3

    if execution_error:
        print(f"会话执行失败: {execution_error}")
        restore_backup()
        return 3
    if not isinstance(result, dict) or result.get("error"):
        print("执行返回异常:", json.dumps(result, ensure_ascii=False)[:800])
        restore_backup()
        return 3

    before = result.get("before") or {}
    after = result.get("after") or {}

    # ---- 只读模式：把当前图打印出来，供人/模型决定改哪里
    if args.list and not ops:
        print("\n--- 当前图上的器件 ---")
        for c in before.get("components") or []:
            print(f"  {str(c.get('designator')):<5} x={c.get('x'):<7} y={c.get('y'):<7} "
                  f"rot={str(c.get('rotation')):<4} id={c.get('primitiveId')}")
        for c in before.get("components") or []:
            pl = c.get("pins") or []
            if not pl:
                continue
            print(f"  {c['designator']} 引脚 {len(pl)} 个：")
            for q in pl[:8]:
                print(f"     {q['number']:<3} {q['name']:<10} ({q['x']},{q['y']})")
        print(f"\n--- 导线 {len(before.get('wires') or [])} 条 ---")
        for w in (before.get("wires") or [])[:40]:
            print(f"  {str(w.get('net')):<8} {w.get('line')}")
        print(f"\n--- 网络符号 {len(before.get('flags') or [])} 个 ---")
        for f in (before.get("flags") or [])[:40]:
            print(f"  {str(f.get('net')):<8} @ ({f.get('x')},{f.get('y')}) rot={f.get('rotation')}")
        print(f"\n--- 网络标签 {len(before.get('labels') or [])} 个 ---")
        for l in (before.get("labels") or [])[:40]:
            print(f"  {str(l.get('net')):<8} '{l.get('text')}' @ ({l.get('x')},{l.get('y')}) rot={l.get('rotation')}")
        if args.report:
            with open(args.report, "w", encoding="utf-8") as f:
                json.dump({"mode": "list", "snapshot": before}, f, ensure_ascii=False, indent=1)
            print(f"\n快照已写入 {args.report}")
        if args.render and result.get("renderB64"):
            raw = base64.b64decode(result["renderB64"])
            out_path = os.path.abspath(args.render)
            os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
            with open(out_path, "wb") as f:
                f.write(raw)
            print(f"渲染图    : {out_path}  ({len(raw)} 字节)")
        elif args.render:
            print(f"渲染图未取到：{result.get('renderErr') or '无返回'}")
        if args.zoom and result.get("zoomB64"):
            raw = base64.b64decode(result["zoomB64"])
            zp = os.path.abspath(args.zoom_out or (os.path.splitext(args.render or "zoom.png")[0] + "_zoom.png"))
            with open(zp, "wb") as f:
                f.write(raw)
            print(f"局部放大  : {zp}  ({len(raw)} 字节)")
        elif args.zoom:
            print(f"局部放大未取到：{result.get('zoomErr') or '无返回'}")
        return 0

    # ---- 改完：先看落盘证据，再重开核验
    after_hash = digest(ef)
    disk_changed = before_hash != after_hash

    session2 = None
    reopened = None
    try:
        session2 = lceda_cli.open_session(path=proj, headless=True)
        label_ids = [rec["detail"]["label"]["primitiveId"] for rec in result.get("ops") or []
                     if rec.get("op") == "resize_wire" and rec.get("ok")]
        label_ids.extend(rec["detail"]["primitiveId"] for rec in result.get("ops") or []
                         if rec.get("op") == "move_label" and rec.get("ok") and rec["detail"].get("wireId"))
        wire_ids = [rec["detail"]["resultId"] for rec in result.get("ops") or []
                    if rec.get("op") == "resize_wire" and rec.get("ok") and rec["detail"].get("segments")]
        rp = {"ops": [], "dryRun": True, "render": bool(args.render), "labelIds": label_ids, "wireIds": wire_ids}
        if zoom:
            rp["zoomRegion"] = zoom
            replacements = {rec["detail"]["primitiveId"]: rec["detail"]["resultId"]
                            for rec in result.get("ops") or []
                            if rec.get("op") == "resize_wire" and rec.get("ok")}
            rp["hideLabelWires"] = [
                replacements.get(wire_id, wire_id) for wire_id in payload_meta.get("hideLabelWires", [])
            ]
        reopened = invoke(session2, rp, timeout=args.timeout)
    except Exception as exc:
        print(f"重开核验失败: {exc}")
    finally:
        if session2:
            try:
                lceda_cli.close_session(session2, required=True)
            except Exception as exc:
                print(f"无法确认核验会话已关闭，暂不还原: {exc}；备份: {bpath}")
                return 3

    persisted = (reopened or {}).get("before") or {}

    problems, notes = [], []
    if not persisted:
        problems.append("未能读取重开后的图页")
    if payload_meta.get("hideLabelWires") and digest(ef) != after_hash:
        problems.append("審查出圖時圖頁檔案發生變化，已取消本次操作。")

    for rec in result.get("ops") or []:
        if not rec.get("ok"):
            problems.append(f"第 {rec.get('index')} 条 ({rec.get('op')}) 失败：{rec.get('detail')}")

    # 期望值只认重开后的状态：那次读到的才是真落盘内容
    tv, tn = verify_touched(result.get("ops") or [], persisted)
    problems.extend(tv)
    notes.extend(tn)

    effective = bool(ops) and canon(before) != canon(persisted)
    if ops and effective and not disk_changed:
        problems.append("文件 md5 未变化 —— save() 没有真正落盘")
    if ops and not effective:
        print("\n注：图上已是目标状态，本次没有产生实际改动（可以安全重复执行）")

    # 网表比对：挪标签/挪符号最容易"看着只是移了一下，其实网络断了"
    nb = parse_nets(result.get("netlistBefore"))
    reopened_netlist = (reopened or {}).get("netlistAfter")
    na = parse_nets(reopened_netlist or result.get("netlistAfter"))
    expected_netlist = payload_meta.get("expectedNetlist")
    if expected_netlist is not None:
        for description, text in (("原圖", result.get("netlistBefore")), ("重開後", reopened_netlist)):
            actual = {name: sorted(f"{ref}-{pin}" for ref, pin in pins)
                      for name, pins in parse_netlist(text or "").items()}
            if actual != expected_netlist:
                changed = [name for name in sorted(set(actual) | set(expected_netlist))
                           if actual.get(name) != expected_netlist.get(name)]
                problems.append(f"{description}的網表與審查報告不符：{', '.join(changed[:5])}")
    if ops and (nb or na):
        if nb != na:
            if (payload_meta.get("allowNetChange") is True):
                warnings_nets.append("网表发生变化（修改单已声明 allowNetChange）")
            else:
                only = []
                for k in sorted(set(nb) | set(na)):
                    if nb.get(k) != na.get(k):
                        only.append(f"{k}: {nb.get(k)} -> {na.get(k)}")
                problems.append("网表被改动（若确实要改网络，请在修改单里写 allowNetChange: true）："
                                + "；".join(only[:3]))
        else:
            print("\n=== 网表 ===\n  未变化：" + str(len(na)) + " 个网络（" + ", ".join(sorted(na)[:6]) + "）")
    problems.extend(verify_untouched(ops, before, persisted, result.get("ops") or []))

    print("\n=== 修改明细 ===")
    for rec in result.get("ops") or []:
        flag = "OK " if rec.get("ok") else "FAIL"
        print(f"  [{flag}] #{rec.get('index')} {rec.get('op')}  {json.dumps(rec.get('detail'), ensure_ascii=False)}")

    print("\n=== 落盘证据 ===")
    print(f"  文件 md5  : {before_hash[:12]} -> {after_hash[:12]}  ({'已变化' if disk_changed else '未变化'})")
    print(f"  save 返回 : {json.dumps(result.get('save'), ensure_ascii=False)}")
    print(f"  改前/改后 : {summarize(before)} -> {summarize(persisted)}")

    if notes:
        print("\n=== 生效项 ===")
        for n in notes[:20]:
            print("  +", n)

    if args.render and (reopened or {}).get("renderB64"):
        raw = base64.b64decode(reopened["renderB64"])
        out_path = os.path.abspath(args.render)
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(raw)
        print(f"\n渲染图    : {out_path}  ({len(raw)} 字节)")
    elif args.render:
        print(f"\n渲染图未取到：{(reopened or {}).get('renderErr') or '无返回'}")

    if args.zoom and (reopened or {}).get("zoomB64"):
        raw = base64.b64decode(reopened["zoomB64"])
        zp = os.path.abspath(args.zoom_out or (os.path.splitext(args.render or "zoom.png")[0] + "_zoom.png"))
        with open(zp, "wb") as f:
            f.write(raw)
        print(f"局部放大  : {zp}  ({len(raw)} 字节)")
    elif args.zoom:
        print(f"局部放大未取到：{(reopened or {}).get('zoomErr') or '无返回'}")

    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump({
                "project": proj,
                "ops": ops,
                "opResults": result.get("ops"),
                "save": result.get("save"),
                "diskChanged": disk_changed,
                "sourceBackup": {"path": bpath, "digest": before_hash} if bpath else None,
                "before": before,
                "afterInSession": after,
                "afterReopened": persisted,
            }, f, ensure_ascii=False, indent=1)
        print(f"报告      : {args.report}")

    print("\n=== 判定 ===")
    if problems:
        restore_backup()
        print("FAIL")
        for p in problems[:12]:
            print("  -", p)
        return 1
    print("PASS：同一工程内原地修改，未授权区域零改动，改动已落盘并在重开后仍生效")
    return 0


if __name__ == "__main__":
    sys.exit(main())
