#!/usr/bin/env python3
"""从既有 GUI 工作阶段只读查询当前图页的 JLCEDA 网表。

用途：使用者已在嘉立创里打开工程、图页已显示时，不启动新会话、不写盘，
直接接管那个 origin=user 的工作阶段，核对当前图页与网表。

只读保证：
- 只调用查询接口（getCurrentSchematicPageInfo / getSplitScreenTree / getNetlist）；
- 不 save、不放置/修改/删除任何图元；
- 前后各取一次 .esch2 的 SHA-256，不一致即判 FAIL；
- 不关闭会话（close_session 对 user 窗口会直接销毁视窗）。
"""

import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lceda_cli  # noqa: E402

PROBE_JS = os.path.join(HERE, "js", "query_net.js")


def projects_root():
    home = os.path.expanduser("~")
    return os.path.join(home, "Documents", "LCEDA-Pro", "projects")


def project_name_of(session):
    """会话标题形如 `preston-xxx | 嘉立创EDA(专业版) - V4.1.126`，取 ` | ` 前的部分。"""
    title = (session.get("title") or "").strip()
    if " | " in title:
        return title.split(" | ", 1)[0].strip()
    return title or None


def find_sch_file(project_name):
    """在工程目录里找第一份 .esch2，用于前后哈希比对。"""
    if not project_name:
        return None
    base = os.path.join(projects_root(), project_name)
    if not os.path.isdir(base):
        return None
    for dirpath, _dirnames, filenames in os.walk(base):
        for name in filenames:
            if name.lower().endswith(".esch2"):
                return os.path.join(dirpath, name)
    return None


def sha256_of(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def pick_session(sessions, wanted_id=None, project=None):
    alive = [s for s in sessions if s.get("status") == "alive"]
    if wanted_id:
        for s in alive:
            if s.get("sessionId") == wanted_id:
                return s, None
        return None, f"会话 {wanted_id} 不在 alive 列表里（可能已关闭）"
    if project:
        hits = [s for s in alive
                if s.get("origin") == "user" and project in (s.get("title") or "")]
        if len(hits) == 1:
            return hits[0], None
        if len(hits) > 1:
            return None, f"匹配到 {len(hits)} 个会话，请用 --session 指定其一"
        return None, f"没有标题包含「{project}」的 user 会话"
    users = [s for s in alive if s.get("origin") == "user"]
    if len(users) == 1:
        return users[0], None
    if not users:
        return None, "没有任何 origin=user 的存活会话（请先在 GUI 里打开工程到图页）"
    return None, f"有 {len(users)} 个 user 会话，请用 --session 或 --project 指定"


def parse_expect(text):
    """`GND=9,+3.3V=8` -> {'GND': 9, '+3.3V': 8}"""
    want = {}
    for piece in (text or "").replace(";", ",").split(","):
        piece = piece.strip()
        if not piece:
            continue
        if "=" not in piece:
            raise SystemExit(f"--expect 格式应为 网络=脚数，收到: {piece}")
        net, num = piece.split("=", 1)
        want[net.strip()] = int(num.strip())
    return want


def main():
    ap = argparse.ArgumentParser(description="只读查询既有 GUI 会话的当前图页网表")
    ap.add_argument("--session", help="会话 ID；不给则按 --project 或唯一的 user 会话自动选择")
    ap.add_argument("--project", help="工程名（会话标题前缀），用于自动定位会话")
    ap.add_argument("--page", default="P1", help="期望的图页名，默认 P1")
    ap.add_argument("--expect", help="期望脚数，如 \"GND=9,+3.3V=8,BOOT0=2\"")
    ap.add_argument("--timeout", type=int, default=120, help="单次 invoke 超时秒数")
    ap.add_argument("--schematic-drc", action="store_true", help="附加原理图 DRC 严格检查，警告也判失败")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    args = ap.parse_args()

    report = {"ok": False, "checks": [], "session": None, "page": None,
              "tabs": [], "netlen": 0, "nets": {}, "sha": {}}

    def check(name, passed, detail=""):
        report["checks"].append({"name": name, "passed": bool(passed), "detail": detail})
        return passed

    # 1) 桥接必须已连通（进程数/窗口句柄都不可靠）
    try:
        info = lceda_cli.doctor()
    except Exception as exc:
        print(f"无法连接 EDA: {exc}")
        return 2
    if not check("桥接已连通", info.get("connected"), f"endpoint={info.get('endpoint')}"):
        print("EDA 未就绪：请先由使用者启动嘉立创并打开工程。")
        print("（代理侧启动的 GUI 会随命令结束被回收，不能代替使用者启动）")
        return 2

    # 2) 选会话
    try:
        sessions = lceda_cli.list_sessions()
    except Exception as exc:
        print(f"读取会话列表失败: {exc}")
        return 2
    session, err = pick_session(sessions, args.session, args.project)
    if not session:
        print(f"找不到可用会话：{err}")
        print("提示：user 会话的 path 恒为 null，只能用 sessionId 或标题定位。")
        return 2
    report["session"] = {
        "sessionId": session.get("sessionId"),
        "origin": session.get("origin"),
        "headless": session.get("headless"),
        "path": session.get("path"),
        "title": session.get("title"),
    }
    check("会话为 GUI 且存活",
          session.get("origin") == "user" and not session.get("headless"),
          f"origin={session.get('origin')} headless={session.get('headless')}")

    # 3) 定位图档，取查询前哈希
    sch = find_sch_file(project_name_of(session))
    report["schFile"] = sch
    report["sha"]["before"] = sha256_of(sch)

    # 4) 只读探针
    try:
        options = {"schematicDrc": True, "page": args.page} if args.schematic_drc else None
        data = lceda_cli.invoke(session["sessionId"], PROBE_JS, args=options, timeout=args.timeout)
    except Exception as exc:
        print(f"探针执行失败: {exc}")
        return 2
    if isinstance(data, str):
        data = json.loads(data)
    report["page"] = data.get("page")
    report["tabs"] = data.get("tabs") or []
    report["netlen"] = data.get("netlen") or 0
    report["nets"] = data.get("nets") or {}
    report["pins"] = data.get("pins") or {}

    page_name = (data.get("page") or {}).get("name")
    check("当前图页存在", bool(page_name), f"page={page_name}")
    check(f"当前图页为 {args.page}", page_name == args.page, f"实际 {page_name}")
    check("图页已渲染为分页",
          any(str(t).startswith(args.page) for t in report["tabs"]),
          f"tabs={report['tabs']}")
    check("网表可解析", report["netlen"] > 0 and bool(report["nets"]) and not data.get("parseErr"),
          data.get("parseErr") or f"{report['netlen']} 字符 / {len(report['nets'])} 个网络")

    if args.schematic_drc:
        violations = data.get("schematicDrc")
        report["schematicDrc"] = violations
        report["schematicDrcError"] = data.get("schematicDrcError")
        check("原理图 DRC 详细结果可用", isinstance(violations, list),
              report["schematicDrcError"] or "需打开指定图页")
        if isinstance(violations, list):
            check("原理图 DRC 严格检查零违规", not violations, f"{len(violations)} 条")

    # 5) 期望脚数
    for net, want in parse_expect(args.expect).items():
        got = report["nets"].get(net)
        check(f"{net} = {want} 脚", got == want, f"实际 {got}")

    # 6) 查询后哈希（只读判定）
    report["sha"]["after"] = sha256_of(sch)
    check("图档 SHA-256 未变",
          report["sha"]["before"] is not None
          and report["sha"]["before"] == report["sha"]["after"],
          f"{str(report['sha']['before'])[:12]} -> {str(report['sha']['after'])[:12]}")

    # 7) 会话仍在（不得因查询而关闭使用者窗口）
    try:
        after_sessions = lceda_cli.list_sessions()
        still = any(s.get("sessionId") == session["sessionId"] and s.get("status") == "alive"
                    for s in after_sessions)
    except Exception:
        still = None
    check("会话保持开启", still is True, f"alive={still}")

    report["ok"] = all(c["passed"] for c in report["checks"])

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 2

    print("=== 只读网表查询 ===")
    print(f"会话    : {report['session']['sessionId']}  origin={report['session']['origin']}"
          f"  headless={report['session']['headless']}  path={report['session']['path']}")
    print(f"标题    : {report['session']['title']}")
    print(f"图页    : {page_name}   分页: {', '.join(report['tabs'])}")
    print(f"网表    : {report['netlen']} 字符 / {len(report['nets'])} 个网络")
    print(f"图档    : {sch}")
    print(f"哈希    : {str(report['sha']['before'])[:12]} -> {str(report['sha']['after'])[:12]}")
    print("\n--- 判定 ---")
    for c in report["checks"]:
        print(f"  [{'PASS' if c['passed'] else 'FAIL'}] {c['name']}"
              + (f"  ({c['detail']})" if c["detail"] else ""))
    print(f"\n=== 判定: {'PASS' if report['ok'] else 'FAIL'} ===")
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
