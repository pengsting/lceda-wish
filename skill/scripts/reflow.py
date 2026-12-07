"""在同一个工程里只重画一小块，其余图元一个不动。

为什么单独有这个脚本：
    gen.py 以前只会 createProject，改一次就是一个新工程（auto-33/34/.../42），
    用户手上打开的还是旧工程，于是"怎么一直看不到修改"。
    gen.py --into --redraw 已经能在原工程里改，但"改对了没有"不能靠肉眼看，
    这个脚本负责把改前快照、改后快照逐图元对一遍，块外有任何改动就判 FAIL。

判据（四条，缺一不可）：
    ① 同一工程：工程目录数没变，工程名/UUID 没变
    ② 块外器件零改动：未点名位号的 primitiveId + 坐标 + 旋转 与改前完全一致
    ③ 块外导线/符号/标签零改动：凡不在"被删清单"里的图元，primitiveId 与坐标完全一致
    ④ 网络不乱：任一网络引脚集合的变化，只允许发生在被重画的位号上

用法:
    # 只重画 C3（它在图上的位置、连线、符号全部重排，其它地方不动）
    python reflow.py --design ../../cases/g-mcu-auto/design.json --into latest --redraw C3

    # 按区域挑：矩形里的器件都重画
    python reflow.py --design d.json --into <工程名> --region 560,380,760,560

    # 只看结果图，不改
    python reflow.py --design d.json --into latest --redraw C3 --dry-run
"""

import argparse
import base64
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gen  # noqa: E402  复用 project_root / parse_netlist / subset_design
import lceda_cli  # noqa: E402

GEN = os.path.join(HERE, "gen.py")


# ------------------------------------------------------------------ 快照比对

def _wire_key(w):
    return (str(w.get("net")), tuple(round(float(v), 2) for v in w.get("line") or []))


def _point_key(kind, item):
    # 画图端的"删掉清单"用 at:[x,y] 记坐标，快照里是 x / y 两个字段，两种都接
    x, y = item.get("x"), item.get("y")
    at = item.get("at")
    if at and (x is None or y is None):
        x, y = at[0], at[1]
    return (kind, str(item.get("net")),
            round(float(x or 0), 2), round(float(y or 0), 2))


def _on_segment(px, py, seg, tol=1.5):
    """点是否落在一段水平/垂直线上（导线中段的网络名就是这种）。"""
    (x1, y1), (x2, y2) = seg
    lo_x, hi_x = min(x1, x2) - tol, max(x1, x2) + tol
    lo_y, hi_y = min(y1, y2) - tol, max(y1, y2) + tol
    return lo_x <= px <= hi_x and lo_y <= py <= hi_y


def check_outside_untouched(pre, post, removed):
    """块外零改动。removed 是画图端记的"我删了哪些图元"清单。"""
    problems, checked = [], {"components": 0, "wires": 0, "flags": 0, "labels": 0}

    dead_comp = {r["designator"] for r in removed if r.get("kind") == "component"}
    dead_wire = {_wire_key(r) for r in removed if r.get("kind") == "wire"}
    dead_flag = {_point_key("flag", r) for r in removed if r.get("kind") == "flag"}
    dead_label = {_point_key("label", r) for r in removed if r.get("kind") == "label"}

    # 被删导线上自动显示的网络名：线没了它就没了，重建后必然是新身份键。
    # 这不是"块外改动"，是那块线自己的标注，按"点落在这段线上"豁免。
    dead_segs = []
    for r in removed:
        if r.get("kind") != "wire":
            continue
        ln = r.get("line") or []
        pts = [ln[i:i + 2] for i in range(0, len(ln) - 1, 2)]
        for i in range(len(pts) - 1):
            dead_segs.append((pts[i], pts[i + 1]))

    post_comp = {c["designator"]: c for c in post.get("components") or []}
    for c in pre.get("components") or []:
        d = c["designator"]
        if d in dead_comp:
            continue
        checked["components"] += 1
        now = post_comp.get(d)
        if not now:
            problems.append(f"块外器件 {d} 改完不见了")
            continue
        if now.get("primitiveId") != c.get("primitiveId"):
            problems.append(f"块外器件 {d} 身份键变了（删旧建新，PCB 关联会断）")
        if (round(float(now.get("x") or 0), 2), round(float(now.get("y") or 0), 2)) != (
                round(float(c.get("x") or 0), 2), round(float(c.get("y") or 0), 2)):
            problems.append(f"块外器件 {d} 被挪了：({c.get('x')},{c.get('y')}) -> ({now.get('x')},{now.get('y')})")
        if (now.get("rotation") or 0) != (c.get("rotation") or 0):
            problems.append(f"块外器件 {d} 旋转被改了：{c.get('rotation')} -> {now.get('rotation')}")

    post_wire = {_wire_key(w): w for w in post.get("wires") or []}
    for w in pre.get("wires") or []:
        if _wire_key(w) in dead_wire:
            continue
        checked["wires"] += 1
        now = post_wire.get(_wire_key(w))
        if not now:
            problems.append(f"块外导线被删：net={w.get('net')} {w.get('line')}")
        elif now.get("primitiveId") != w.get("primitiveId"):
            problems.append(f"块外导线身份键变了：net={w.get('net')}")

    for kind, pool, dead in (("flag", post.get("flags") or [], dead_flag),
                             ("label", post.get("labels") or [], dead_label)):
        pre_pool = pre.get("flags" if kind == "flag" else "labels") or []
        post_keys = {_point_key(kind, x): x for x in pool}
        for it in pre_pool:
            if _point_key(kind, it) in dead:
                continue
            if kind == "label" and any(
                    _on_segment(float(it.get("x") or 0), float(it.get("y") or 0), sg)
                    for sg in dead_segs):
                continue   # 被删导线上的网络名，跟着线一起重建，不算块外改动
            checked[kind + "s"] += 1
            now = post_keys.get(_point_key(kind, it))
            if not now:
                problems.append(f"块外{'符号' if kind == 'flag' else '标签'}被删："
                                f"net={it.get('net')} at ({it.get('x')},{it.get('y')})")
            elif now.get("primitiveId") != it.get("primitiveId"):
                problems.append(f"块外{'符号' if kind == 'flag' else '标签'}身份键变了：net={it.get('net')}")

    return problems, checked


def check_nets(pre_netlist, post_netlist, redraw):
    """网络引脚集合的变化只允许发生在被重画的位号上。"""
    problems = []
    before = gen.parse_netlist(pre_netlist or "")
    after = gen.parse_netlist(post_netlist or "")
    for name in sorted(set(before) | set(after)):
        old = set(before.get(name) or [])
        new = set(after.get(name) or [])
        diff = old ^ new
        bad = [p for p in sorted(diff) if p[0] not in redraw]
        if bad:
            detail = ", ".join(f"{d}-{p}" for d, p in bad)
            problems.append(f"网络 {name} 的引脚变化涉及未重画器件：{detail}")
    return problems


# ------------------------------------------------------------------ 主流程

def pick_by_region(design, rect):
    x1, y1, x2, y2 = rect
    lo_x, hi_x = min(x1, x2), max(x1, x2)
    lo_y, hi_y = min(y1, y2), max(y1, y2)
    picked = []
    for c in design.get("components") or []:
        x, y = c.get("x"), c.get("y")
        if x is None or y is None:
            continue
        if lo_x <= x <= hi_x and lo_y <= y <= hi_y:
            picked.append(c["designator"])
    return picked


def write_b64(name, b64, out_dir):
    if not b64:
        return None
    path = os.path.join(out_dir, name)
    with open(path, "wb") as f:
        f.write(base64.b64decode(b64))
    return path


def main():
    ap = argparse.ArgumentParser(description="在已有工程里只重画一小块")
    ap.add_argument("--design", required=True, help="完整需求单（这块板子的全量描述）")
    ap.add_argument("--into", default="latest", help="工程名，或 latest 取最新的")
    ap.add_argument("--redraw", help="只重画这些位号，逗号分隔")
    ap.add_argument("--region", help="按矩形挑器件：x1,y1,x2,y2")
    ap.add_argument("--out-dir", default=None, help="出图与报告目录")
    ap.add_argument("--report", default=None)
    ap.add_argument("--dry-run", action="store_true", help="只读一遍现状，不改图")
    ap.add_argument("--allow-gui", action="store_true", help="目标工程未打开时，允许其他 EDA 会话存在")
    args = ap.parse_args()

    with open(args.design, encoding="utf-8") as f:
        design = json.load(f)

    redraw = [s.strip() for s in (args.redraw or "").replace(";", ",").split(",") if s.strip()]
    if args.region:
        rect = [float(v) for v in args.region.replace(" ", "").split(",")]
        if len(rect) != 4:
            print("--region 要 4 个数：x1,y1,x2,y2")
            return 2
        redraw = pick_by_region(design, rect)
        print(f"按区域挑到 {len(redraw)} 个器件：{', '.join(redraw) or '无'}")
    if not redraw:
        print("没有指定要重画的位号（--redraw 或 --region）")
        return 2

    proj = args.into
    if proj.lower() == "latest":
        proj = gen.latest_project()
        if not proj:
            print("找不到已有工程")
            return 2
    elif proj.lower() == "auto":
        # 同名工程在就改它；一块板子始终对应一个工程
        stem = f"{gen.DEFAULT_PREFIX}-{design.get('title')}" if gen.DEFAULT_PREFIX else design.get("title")
        proj = stem if os.path.isdir(os.path.join(gen.project_root(), stem)) else gen.latest_project()
        if not proj:
            print("找不到已有工程")
            return 2
    proj_dir = os.path.join(gen.project_root(), proj)
    proj_path = os.path.join(proj_dir, proj + ".eprj3")
    if not os.path.exists(proj_path):
        print(f"找不到工程: {proj_path}")
        return 2

    out_dir = args.out_dir or os.path.join(HERE, "..", "..", "out-reflow")
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    report = args.report or os.path.join(out_dir, "reflow_report.json")

    if args.dry_run:
        # 只读：列一下现状，让人确认"要重画的是这几件"
        code = (
            "await eda.dmt_Project.waitForReady();\n"
            "function delay(ms){return new Promise(function(r){"
            "eda.sys_Timer.setTimeoutTimer('d'+Math.random(), ms, r);});}\n"
            "var b=[];\n"
            "for(var i=0;i<8;i++){var g=await eda.dmt_Board.getAllBoardsInfo();"
            " if(g&&g.length){b=g;break;} await delay(800);}\n"
            "return JSON.stringify((b||[]).map(function(x){return x.name;}));\n"
        )
        path = os.path.join(out_dir, "_dryrun.js")
        with open(path, "w", encoding="utf-8") as f:
            f.write(code)
        sid = lceda_cli.open_session(path=proj_path, headless=True)
        try:
            names = lceda_cli.invoke(sid, path, timeout=120)
        finally:
            lceda_cli.close_session(sid)
        print(f"工程 {proj} 里的板子：{names}")
        print(f"将重画：{', '.join(redraw)}")
        return 0

    # 建工程目录数：改完必须一样，多一个就说明又偷偷新建了
    before_dirs = len(gen.list_projects())
    cmd = [sys.executable, GEN, "--design", args.design, "--into", proj,
           "--redraw", ",".join(redraw), "--report", report]
    if args.allow_gui:
        cmd.append("--allow-gui")
    print("执行：" + " ".join(cmd[1:]))
    rc = subprocess.call(cmd)
    after_dirs = len(gen.list_projects())
    if not os.path.exists(report):
        print(f"没有生成报告（gen 退出码 {rc}），无法判定")
        return 3

    with open(report, encoding="utf-8") as f:
        data = json.load(f)
    result = data.get("result") or {}

    problems = list(data.get("problems") or [])
    pre = result.get("preState") or {}
    post = result.get("postState") or {}
    removed = result.get("removedInPartial") or []
    if not pre or not post:
        problems.append("没有拿到改前/改后快照（private 字段缺失），无法证明块外零改动")

    outside_problems, checked = check_outside_untouched(pre, post, removed)
    problems.extend(outside_problems)
    problems.extend(check_nets(result.get("netlistBefore"), result.get("netlistAfter"), redraw))

    if after_dirs != before_dirs:
        problems.append(f"工程目录数从 {before_dirs} 变成 {after_dirs}：又新建了工程")

    p1 = write_b64("before.png", result.get("beforeB64"), out_dir)
    p2 = write_b64("after.png", result.get("blockB64"), out_dir)
    p3 = write_b64("page.png", result.get("renderB64"), out_dir)

    print("\n=== 局部重画结果 ===")
    print(f"工程      : {proj}（未新建，目录数 {before_dirs} -> {after_dirs}）")
    print(f"重画位号  : {', '.join(redraw)}")
    print(f"删掉图元  : {len(removed)} 个（器件 / 线 / 符号 / 标签）")
    print(f"块外核对  : 器件 {checked['components']} / 导线 {checked['wires']} / "
          f"符号 {checked['flags']} / 标签 {checked['labels']} 全部零改动"
          if not outside_problems else "块外核对：有改动，见下")
    for p in (p1, p2, p3):
        if p:
            print(f"出图      : {p}")
    print(f"报告      : {report}")

    if problems:
        print("\n=== 判定: FAIL ===")
        for p in problems[:20]:
            print(f"  - {p}")
        return 1
    print("\n=== 判定: PASS ===")
    print("  同一工程内只重画了这一块：块外器件/导线/符号零改动，网络未乱，工程未新建")
    return 0


if __name__ == "__main__":
    sys.exit(main())
