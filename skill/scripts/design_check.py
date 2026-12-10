"""需求单（design.json）静态校验：不启动 EDA，先判定这份需求单能不能拿去生成。

用法:
    python design_check.py cases/d-power/design.json
    python design_check.py design.json --json

为什么要有它：自然语言入口里，翻译这一步由模型完成，模型会编出不存在的引脚、
重复的位号、少一个坐标的器件。这些错误如果留到生成阶段才发现，要白等两三分钟
并留下半成品工程。这个脚本把检查提前到毫秒级，并且错误信息是给模型看的
（结构化的、指出具体位置），可以直接回灌给模型让它自己改。

只依赖标准库。退出码 0 = 可生成，1 = 有错误。
"""

import argparse
import json
import math
import re
import sys

PIN_REF = re.compile(r"^[A-Za-z][A-Za-z0-9_]*\.[A-Za-z0-9_]+$")
LCSC = re.compile(r"^C\d+$")


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate_pin_stub_length(obj, where, pin_labels):
    if "pinStubLength" not in obj:
        return []
    length = obj["pinStubLength"]
    if not pin_labels:
        return [f"{where}pinStubLength 需要 wiringStyle 为 pin-labels"]
    if type(length) is not int or length <= 0 or length % 5:
        return [f"{where}pinStubLength 必须是 5 的正整数倍"]
    return []


def validate_routes(routes, pins, where):
    if not isinstance(routes, list) or not routes:
        return [f"{where}.routes 必须是非空路径数组"]
    errors = []
    routed = set()
    for index, path in enumerate(routes):
        label = f"{where}.routes[{index}]"
        if not isinstance(path, list) or len(path) < 2:
            errors.append(f"{label} 至少需要两个点")
            continue
        valid = True
        for point in path:
            if isinstance(point, str) and point in pins:
                routed.add(point)
            elif not (isinstance(point, list) and len(point) == 2
                      and all(_num(v) and math.isfinite(v) for v in point)):
                errors.append(f"{label} 的点必须是该网络的引脚引用或有限的 [x, y] 坐标")
                valid = False
        if valid:
            for segment, (start, end) in enumerate(zip(path, path[1:])):
                if isinstance(start, list) and isinstance(end, list):
                    if (start[0] == end[0]) == (start[1] == end[1]):
                        errors.append(f"{label} 第 {segment + 1} 段须为非零水平或垂直线：{start} → {end}")
    if len(routed) < 2:
        errors.append(f"{where}.routes 必须直连至少两个不同的引脚")
    return errors


def validate_schematic_blocks(blocks, components):
    if not isinstance(blocks, list) or not blocks:
        return ["schematicBlocks 必须是非空数组"]
    errors = []
    by_ref = {part["designator"]: part for part in components
              if isinstance(part, dict) and isinstance(part.get("designator"), str)}
    placed = set()
    frames = []
    for index, block in enumerate(blocks):
        where = f"schematicBlocks[{index}]"
        if not isinstance(block, dict):
            errors.append(f"{where} 必须是对象")
            continue
        for key in ("title", "note"):
            value = block.get(key)
            if not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1:
                errors.append(f"{where}.{key} 必须是一行非空文字")

        bounds = block.get("bounds")
        valid = (
            isinstance(bounds, list) and len(bounds) == 4
            and all(_num(v) and math.isfinite(v) for v in bounds)
            and bounds[2] > bounds[0] and bounds[3] > bounds[1]
        )
        if not valid:
            errors.append(f"{where}.bounds 必须是有效的 [minX, minY, maxX, maxY]")
        else:
            x1, y1, x2, y2 = bounds
            for other, (left, bottom, right, top) in frames:
                if max(x1, left) < min(x2, right) and max(y1, bottom) < min(y2, top):
                    errors.append(f"{where} 与 schematicBlocks[{other}] 的框线区域重叠")
            frames.append((index, bounds))

        refs = block.get("components")
        if not isinstance(refs, list) or not refs:
            errors.append(f"{where}.components 必须是非空位号数组")
            continue
        for ref in refs:
            if not isinstance(ref, str) or ref not in by_ref:
                errors.append(f"{where} 引用了未定义的位号 {ref}")
                continue
            if ref in placed:
                errors.append(f"{where} 的位号 {ref} 已被分区使用")
            placed.add(ref)
            x, y = by_ref[ref].get("x"), by_ref[ref].get("y")
            if valid and (not _num(x) or not _num(y) or not (x1 < x < x2 and y1 < y < y2)):
                errors.append(f"{where} 的位号 {ref} 需要位于区框内部的 x/y 坐标")
        annotations = block.get("annotations", [])
        if not isinstance(annotations, list):
            errors.append(f"{where}.annotations 必须是数组")
            continue
        anchors = set()
        for n, item in enumerate(annotations):
            field = f"{where}.annotations[{n}]"
            if not isinstance(item, dict):
                errors.append(f"{field} 必须是对象")
                continue
            if not isinstance(item.get("ref"), str) or item["ref"] not in refs:
                errors.append(f"{field}.ref 须是区内位号")
            content = item.get("text")
            if not isinstance(content, str) or not content.strip() or len(content.splitlines()) != 1:
                errors.append(f"{field}.text 必须是一行非空文字")
            at = item.get("at")
            if not isinstance(at, list) or len(at) != 2 or not all(_num(v) and math.isfinite(v) for v in at):
                errors.append(f"{field}.at 须是有效的 [x, y] 坐标")
                continue
            x, y = at
            if valid and not (x1 + 8 < x < x2 - 8 and y1 + 8 < y < y2 - 66):
                errors.append(f"{field}.at 需要避开区框边距及标题区")
            if (x, y) in anchors:
                errors.append(f"{field}.at 与另一条标注重叠")
            anchors.add((x, y))
    return errors


def validate(design):
    """返回 (errors, warnings, summary)。errors 非空即不可生成。"""
    errors, warnings = [], []

    if not isinstance(design, dict):
        return ["需求单顶层必须是 JSON 对象"], [], {}

    title = design.get("title")
    if not isinstance(title, str) or not title.strip():
        errors.append("title 缺失或为空：工程名要用它，建议英文短横线命名，如 5v-to-3v3-ldo")
    elif not re.match(r"^[A-Za-z0-9._-]+$", title.strip()):
        warnings.append(
            f"title「{title}」含中文或空格：能生成，但工程目录名会出现中文，跨机器复现时容易出问题"
        )

    comps = design.get("components")
    if not isinstance(comps, list) or not comps:
        errors.append("components 必须是至少含一个器件的数组")
        comps = []

    pin_labels = design.get("wiringStyle") == "pin-labels"
    errors.extend(validate_pin_stub_length(design, "", pin_labels))
    seen = {}
    for i, c in enumerate(comps):
        where = f"components[{i}]"
        if not isinstance(c, dict):
            errors.append(f"{where} 必须是对象")
            continue
        d = c.get("designator")
        if not isinstance(d, str) or not d.strip():
            errors.append(f"{where} 缺少 designator（位号，如 R1）")
        elif d in seen:
            errors.append(f"{where} 位号 {d} 与 components[{seen[d]}] 重复")
        else:
            seen[d] = i

        lcsc = c.get("lcsc")
        device = c.get("libraryDevice")
        if device is not None:
            if lcsc is not None:
                errors.append(f"{where}（{d}）請在 lcsc 與 libraryDevice 中擇一")
            if (not isinstance(device, dict) or set(device) != {"name", "libraryUuid"}
                    or not isinstance(device.get("name"), str) or not device["name"].strip()
                    or not isinstance(device.get("libraryUuid"), str)
                    or not re.fullmatch(r"[0-9a-fA-F]{32}", device["libraryUuid"])):
                errors.append(f"{where}（{d}）libraryDevice 須提供精確器件名及 32 位庫 UUID")
            if not pin_labels:
                errors.append(f"{where}（{d}）libraryDevice 需要 wiringStyle 為 pin-labels")
        elif not isinstance(lcsc, str) or not lcsc.strip():
            errors.append(f"{where}（{d or '?'}）缺少 lcsc：必须给立创 C 编号")
        elif not LCSC.match(lcsc.strip()):
            errors.append(
                f"{where}（{d}）lcsc「{lcsc}」不是立创编号：应为 C 加数字，如 C25804"
            )

        for axis in ("x", "y"):
            if axis in c and not _num(c[axis]):
                errors.append(f"{where}（{d}）{axis} 必须是数字")

        if "rotation" in c and not _num(c["rotation"]):
            errors.append(f"{where}（{d}）rotation 必须是数字（度）")
        errors.extend(validate_pin_stub_length(c, f"{where}.", pin_labels))
        attribute_positions = c.get("attributePositions", {})
        if not isinstance(attribute_positions, dict):
            errors.append(f"{where}.attributePositions 必须使用属性名作为键")
        else:
            for key, position in attribute_positions.items():
                if not (key.strip() and isinstance(position, list) and len(position) == 2
                        and all(_num(v) and math.isfinite(v) for v in position)):
                    errors.append(f"{where}.attributePositions[{key}] 必须是有限的 [x, y] 坐标")

    if comps and not any("x" in c for c in comps if isinstance(c, dict)):
        warnings.append("没有器件给坐标：将按默认间距自动排开，可读性差，建议显式给 x/y")

    if design.get("schematicPaper") not in (None, "A4", "A3", "A2", "A1", "A0"):
        errors.append("schematicPaper 必须是横向图纸 A4、A3、A2、A1 或 A0")

    if "schematicBlocks" in design:
        errors.extend(validate_schematic_blocks(design["schematicBlocks"], comps))

    wires = design.get("wires", [])
    if not isinstance(wires, list):
        errors.append("wires 必须是数组")
        wires = []

    pin_pattern = re.compile(r"^[A-Za-z][A-Za-z0-9_]*\.[A-Za-z0-9_]+(?: [A-Za-z0-9_]+)*$") if pin_labels else PIN_REF
    if design.get("wiringStyle") not in (None, "pin-labels"):
        errors.append("wiringStyle 必须是 pin-labels，或省略以使用常规导线")

    net_pins, pins_used_by = {}, {}
    for i, w in enumerate(wires):
        where = f"wires[{i}]"
        if not isinstance(w, dict):
            errors.append(f"{where} 必须是对象")
            continue
        pins = w.get("pins")
        if not isinstance(pins, list) or (not pins if pin_labels else len(pins) != 2):
            errors.append(f"{where} 的 pins 必须是非空数组" if pin_labels else f"{where} 的 pins 必须是正好两个元素的数组")
            continue

        refs = []
        for p in pins:
            if not isinstance(p, str) or not pin_pattern.fullmatch(p):
                errors.append(f"{where} 的引脚「{p}」格式不对：应为 位号.引脚号，如 U1.1")
                continue
            ref, pin = p.split(".", 1)
            if ref not in seen:
                errors.append(f"{where} 引用了不存在的位号「{ref}」：已定义 {sorted(seen) or '无'}")
                continue
            if p in pins_used_by:
                w2 = pins_used_by[p]
                if w2 != w.get("net"):
                    errors.append(
                        f"引脚 {p} 同时出现在网络「{w2}」和「{w.get('net')}」：一个引脚只能属于一个网络"
                    )
                else:
                    warnings.append(
                        f"引脚 {p} 被多段导线并入同一网络「{w2}」（多段拼网时正常，仅提示）"
                    )
            pins_used_by[p] = w.get("net")
            refs.append((ref, pin))

        net = w.get("net")
        if not isinstance(net, str) or not net.strip():
            errors.append(f"{where} 缺少 net（网络名）：同名即同网，建议用 VBUS / GND / +3V3 这类含义名")
        else:
            for ref, pin in refs:
                net_pins.setdefault(net, set()).add((ref, pin))

        via = w.get("via")
        if via is not None:
            if not isinstance(via, list):
                errors.append(f"{where} 的 via 必须是坐标数组，如 [[230,190],[230,210]]")
            else:
                for j, pt in enumerate(via):
                    if not (isinstance(pt, list) and len(pt) == 2 and all(_num(v) for v in pt)):
                        errors.append(f"{where} 的 via[{j}] 必须是 [x, y] 两个数字")
        if "routes" in w:
            if not pin_labels or via is not None:
                errors.append(f"{where}.routes 需要 pin-labels 模式，且不能与 via 并用")
            else:
                errors.extend(validate_routes(w["routes"], pins, where))
        if "routeLabel" in w:
            label = w["routeLabel"]
            if "routes" not in w:
                errors.append(f"{where}.routeLabel 需要 routes")
            elif label is not False and not (isinstance(label, list) and len(label) == 2
                                             and all(_num(v) and math.isfinite(v) for v in label)):
                errors.append(f"{where}.routeLabel 必须为 false 或导线上的 [x, y] 坐标")

    if comps and not wires:
        errors.append("没有 wires：电路没有电气连接，生成出来是孤立器件，DRC 也不会报错")

    unconnected = sorted(set(seen) - {r for pairs in net_pins.values() for r, _ in pairs})
    if unconnected:
        warnings.append(f"这些器件没有任何连接：{', '.join(unconnected)}（若有意悬空可忽略）")

    placement = design.get("pcbPlacement")
    if placement is not None:
        if not isinstance(placement, dict):
            errors.append("pcbPlacement 必须是对象")
        else:
            outline = placement.get("outlineMil")
            outline_ok = (isinstance(outline, list) and len(outline) == 2
                          and all(_num(v) and v > 0 for v in outline))
            if not outline_ok:
                errors.append("pcbPlacement.outlineMil 必须是两个正数 [宽, 高]")
            sites = placement.get("components")
            if not isinstance(sites, dict) or set(sites) != set(seen):
                errors.append("pcbPlacement.components 必须覆盖需求单中的全部位号")
            elif outline_ok:
                for ref, site in sites.items():
                    if (not isinstance(site, list) or len(site) != 3 or not all(_num(v) for v in site)
                            or not (0 < site[0] < outline[0] and 0 < site[1] < outline[1])):
                        errors.append(f"pcbPlacement.components.{ref} 必须是板内的 [x, y, rotation]")

    board = design.get("board", {})
    if not isinstance(board, dict):
        errors.append("board 必须是对象")
    else:
        for k in ("marginX", "marginY"):
            if k in board and not _num(board[k]):
                errors.append(f"board.{k} 必须是数字（单位 mm）")
        for k in ("marginX", "marginY"):
            if k in board and _num(board[k]) and not (3 <= board[k] <= 100):
                warnings.append(f"board.{k}={board[k]} mm 超出常见范围（3~100），板子会过大或过小")

    allow = design.get("allowWarnings", [])
    if allow and not isinstance(allow, list):
        errors.append("allowWarnings 必须是字符串数组，如 [\"CHECKFLOATPIN:U1.4\"]")
    note = design.get("allowWarningsNote", {})
    if allow and isinstance(allow, list):
        if not isinstance(note, dict):
            errors.append("allowWarningsNote 必须是对象：规则码 -> 理由")
        else:
            missing = [a for a in allow if not (note or {}).get(a)]
            if missing:
                errors.append(
                    "以下警告没有写理由（allowWarningsNote 里缺键）：" + ", ".join(map(str, missing))
                )

    if design.get("faults"):
        warnings.append("design 里出现了 faults：那是收敛案例（converge）的字段，生成流程会忽略它")

    summary = {
        "title": title,
        "components": len(comps),
        "wires": len(wires),
        "nets": {k: sorted(f"{r}.{p}" for r, p in v) for k, v in net_pins.items()},
        "pins_used": len(pins_used_by),
    }
    if pin_labels and not errors:
        check_block_wiring(design, net_pins, errors)
    return errors, warnings, summary


def check_block_wiring(design, net_pins, errors):
    """Find components with local peers but no direct wire to any of them."""
    net_components = [{ref for ref, _ in pins} for pins in net_pins.values()]
    direct_groups = [
        {point.split(".", 1)[0] for path in wire["routes"] for point in path
         if isinstance(point, str)}
        for wire in design.get("wires", []) if "routes" in wire
    ]

    def local_peers(groups, members):
        peers = set()
        for group in groups:
            local = members & group
            if len(local) >= 2:
                peers.update(local)
        return peers

    for block in design.get("schematicBlocks", []):
        members = set(block["components"])
        missing = local_peers(net_components, members) - local_peers(direct_groups, members)
        if missing:
            refs = ", ".join(sorted(missing))
            errors.append(f"功能区「{block['title']}」的 {refs} 缺少到同区器件的实线，请用 routes 直连")


def main():
    ap = argparse.ArgumentParser(description="校验需求单 JSON 是否可生成")
    ap.add_argument("design")
    ap.add_argument("--json", action="store_true", help="输出 JSON 结果")
    ap.add_argument("--brief", action="store_true", help="只输出统计、错误与提醒")
    args = ap.parse_args()

    try:
        with open(args.design, encoding="utf-8") as f:
            design = json.load(f)
    except FileNotFoundError:
        print(f"文件不存在: {args.design}")
        return 1
    except json.JSONDecodeError as exc:
        print(f"JSON 解析失败（第 {exc.lineno} 行第 {exc.colno} 列）: {exc.msg}")
        return 1

    errors, warnings, summary = validate(design)
    nets = summary.get("nets", {})

    if args.json:
        if args.brief:
            summary = {key: value for key, value in summary.items() if key != "nets"}
            summary["net_count"] = len(nets)
        print(json.dumps(
            {"ok": not errors, "errors": errors, "warnings": warnings, "summary": summary},
            ensure_ascii=False, indent=2))
        return 0 if not errors else 1

    print(f"需求单: {args.design}")
    print(f"工程名: {summary.get('title')}")
    print(f"器件  : {summary.get('components')}   网络: {len(nets)}"
          f"   引脚使用: {summary.get('pins_used')}")
    if not args.brief:
        for net, pins in nets.items():
            print(f"  {net:<10} {', '.join(pins)}")

    if warnings:
        print("\n提醒:")
        for w in warnings:
            print(f"  ! {w}")

    if errors:
        print("\n错误:")
        for e in errors:
            print(f"  - {e}")
        print("\n判定: FAIL（不可生成）")
        return 1

    print("\n判定: PASS（可交给 gen.py 生成）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
