"""启动 / 接管嘉立创 EDA，并确认「启动指令返回后仍可用」。

用法：
  python skill/scripts/open_eda.py --project preston-stm32f103rct6-minsys-auto
  python skill/scripts/open_eda.py --path <...>.eprj3 --wait 30
  python skill/scripts/open_eda.py --check        # 只查验，不启动（不产生任何会话）

判据（三条全满足才 PASS，退出 0）：
  1. 有可见窗口（lceda-pro 进程里 MainWindowHandle 非 0）
  2. doctor 的 value.connected == true
  3. session list 里该工程对应的会话 status == alive

硬规则（2026-12-07 实测，违反会出问题）：
  - **已在运行时不要再调 open**：同一工程再 open 会新建第二个会话（renderId 2），
    两个会话同时指向同一工程，之后 invoke 会不知道改的是哪一个。已有就只用 activate。
  - **不要用 Start-Process 启动**：那样拉起的窗口会随命令结束消失；
    正确入口是 `lceda-pro open [--path]`（由 CLI 自己持有窗口）。
  - PowerShell 抓不到本程序 stdout，必须用管道；本脚本走 subprocess 捕获，无此问题。
"""

import argparse
import ctypes
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import gen  # noqa: E402  只为复用 project_root / latest_project
import lceda_cli  # noqa: E402


# ---------------------------------------------------------------- 窗口检测

def _lceda_pids():
    """tasklist 输出是 GBK，用 utf-8 解码会崩（踩过）。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq lceda-pro.exe", "/FO", "CSV", "/NH"],
            capture_output=True, timeout=20,
        )
        text = out.stdout.decode("gbk", errors="replace")
    except Exception:
        return []
    pids = []
    for line in text.splitlines():
        parts = [x.strip().strip('"') for x in line.split(",")]
        if parts and parts[0].lower().startswith("lceda-pro"):
            try:
                pids.append(int(parts[1]))
            except (IndexError, ValueError):
                pass
    return pids


def visible_windows(pids=None):
    """返回 [{hwnd, pid, title}]，只算「可见 + 有标题」的顶层窗口。"""
    if os.name != "nt":
        return []
    if pids is None:
        pids = _lceda_pids()
    wanted = set(pids)
    if not wanted:
        return []

    user32 = ctypes.windll.user32
    found = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        hwnd = hwnd or 0
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length == 0:
            return True
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in wanted:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            found.append({"hwnd": hwnd, "pid": int(pid.value), "title": buf.value})
        return True

    user32.EnumWindows(proto(_cb), 0)
    return found


# ---------------------------------------------------------------- 会话匹配

def _same_project(session, target_path, project_name):
    """cli 会话带 path；user 会话 path 恒为 null，只能比标题前缀。"""
    raw = session.get("path")
    if raw:
        return os.path.normcase(os.path.realpath(raw)) == os.path.normcase(
            os.path.realpath(target_path))
    title = (session.get("title") or "").split(" | ", 1)[0].strip()
    if not title or not project_name:
        return False
    title = title.replace("/", os.sep).replace("\\", os.sep)
    return os.path.normcase(os.path.basename(title.rstrip(os.sep))) == os.path.normcase(
        project_name)


def find_sessions(target_path, project_name):
    out = []
    for s in lceda_cli.list_sessions():
        if s.get("status") != "alive" or not s.get("sessionId"):
            continue
        if _same_project(s, target_path, project_name):
            out.append(s)
    return out


# ---------------------------------------------------------------- 查验

def verify(target_path, project_name, expected_sid=None):
    """返回 (ok, rows)。rows 为 [(名称, 是否通过, 说明)]。"""
    rows = []

    wins = visible_windows()
    rows.append(("可见窗口", bool(wins),
                 f"{len(wins)} 个" + (f"，PID {wins[0]['pid']}，句柄 {wins[0]['hwnd']}"
                                    if wins else "（没有可见窗口）")))

    try:
        info = lceda_cli.doctor()
        connected = bool(info.get("connected"))
        rows.append(("桥接 connected", connected,
                     f"{info.get('bridgeVersion')}" if connected else "未连通"))
    except Exception as exc:  # noqa: BLE001
        rows.append(("桥接 connected", False, f"探测失败: {exc}"))
        connected = False

    sid, alive, extra = None, False, ""
    if connected:
        try:
            hits = find_sessions(target_path, project_name)
            if expected_sid:
                hits = [h for h in hits if h.get("sessionId") == expected_sid]
            if hits:
                hits.sort(key=lambda h: h.get("renderId") or 0)
                sid = hits[0]["sessionId"]
                alive = True
                extra = (f"{sid[:8]}… origin={hits[0].get('origin')} "
                         f"headless={hits[0].get('headless')} renderId={hits[0].get('renderId')}")
                if len(hits) > 1:
                    extra += f"  ⚠ 同工程有 {len(hits)} 个 alive 会话"
            else:
                extra = "没有匹配该工程的 alive 会话"
        except Exception as exc:  # noqa: BLE001
            extra = f"session list 失败: {exc}"
    rows.append(("会话 alive", alive, extra))

    return all(ok for _, ok, _ in rows), rows, sid


# ---------------------------------------------------------------- 启动

def launch(target_path, wait_seconds):
    """调用 open --path（可见窗口）。返回 (sessionId, 耗时秒)。"""
    t0 = time.time()
    payload = lceda_cli.run(["open", "--path", target_path], timeout=300)
    value = payload.get("value") or {}
    sid = value.get("sessionId")
    if not payload.get("ok") or not sid:
        raise lceda_cli.CliError(f"open 未返回 sessionId: {payload}")
    if value.get("headless"):
        raise lceda_cli.CliError("open 返回 headless=true，没开可见窗口")
    return sid, round(time.time() - t0, 1)


def activate():
    payload = lceda_cli.run(["activate"], timeout=60)
    return bool(payload.get("ok"))


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="启动或接管嘉立创 EDA 并验证可用")
    ap.add_argument("--project", help="工程目录名（projects 下），如 preston-stm32f103rct6-minsys-auto")
    ap.add_argument("--path", dest="eprj", help="直接给 .eprj3 路径（优先于 --project）")
    ap.add_argument("--check", action="store_true", help="只查验，不启动")
    ap.add_argument("--wait", type=int, default=30, help="启动返回后等待多少秒再查验（默认 30）")
    args = ap.parse_args()

    # 解析目标工程
    if args.eprj:
        target = os.path.abspath(args.eprj)
        name = os.path.splitext(os.path.basename(target))[0]
    else:
        name = args.project or gen.latest_project()
        if not name:
            print("没有指定工程，且 projects 下找不到可用工程。用 --project 或 --path 指定。")
            return 2
        target = os.path.join(gen.project_root(), name, name + ".eprj3")
    if not os.path.isfile(target):
        print(f"找不到工程文件: {target}")
        return 2

    print(f"目标工程: {target}")

    if args.check:
        ok, rows, sid = verify(target, name)
        for label, good, note in rows:
            print(f"  [{'PASS' if good else 'FAIL'}] {label}: {note}")
        print("\n判定:", "PASS" if ok else "FAIL")
        return 0 if ok else 2

    # 先看是否已经有实例/会话，避免重复 open 造出第二个会话
    connected = False
    try:
        connected = bool(lceda_cli.doctor().get("connected"))
    except Exception:  # noqa: BLE001
        connected = False

    existing = []
    if connected:
        try:
            existing = find_sessions(target, name)
        except Exception:  # noqa: BLE001
            existing = []

    if existing:
        existing.sort(key=lambda s: s.get("renderId") or 0)
        sid = existing[0]["sessionId"]
        print(f"沿用现有会话: {sid}")
        if len(existing) > 1:
            print(f"  ⚠ 同工程有 {len(existing)} 个 alive 会话，"
                  f"取 renderId 最小的一个；建议用 session close 关掉多余的。")
        activate()
        mode = "沿用"
    else:
        print("没有可用会话，调用 open --path 启动可见窗口…")
        sid, elapsed = launch(target, args.wait)
        print(f"启动返回: {sid}（耗时 {elapsed} 秒）")
        mode = "新启动"
        if args.wait > 0:
            print(f"等待 {args.wait} 秒后查验…")
            time.sleep(args.wait)

    ok, rows, _ = verify(target, name, expected_sid=sid)
    print(f"\n查验（{mode}，{time.strftime('%H:%M:%S')}）:")
    for label, good, note in rows:
        print(f"  [{'PASS' if good else 'FAIL'}] {label}: {note}")
    print("\n判定:", "PASS" if ok else "FAIL")
    print(f"sessionId: {sid}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
