"""封装 lceda-pro 命令行调用。

所有脚本只通过本模块接触 CLI，避免各处重复写路径查找与 JSON 解析。
"""

import json
import locale
import os
import re
import shutil
import subprocess

FALLBACK_PATHS = [
    r"D:\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"%LOCALAPPDATA%\Programs\lceda-pro\lceda-pro.exe",
    "/Applications/lceda-pro.app/Contents/MacOS/lceda-pro",
]

MIN_CLIENT_VERSION = "4.1.94"


class CliError(RuntimeError):
    pass


def find_exe():
    exe = shutil.which("lceda-pro")
    if exe:
        return exe
    for raw in FALLBACK_PATHS:
        p = os.path.expandvars(raw)
        if p and os.path.isfile(p):
            return p
    return None


def require_exe():
    exe = find_exe()
    if not exe:
        raise CliError(
            "找不到 lceda-pro。请安装嘉立创EDA专业版 4.1.94 及以上版本，"
            "或把安装目录加入 PATH。"
        )
    return exe


def run_text(args, timeout=60):
    exe = require_exe()
    proc = subprocess.run(
        [exe, *args],
        capture_output=True,
        timeout=timeout,
    )
    def decode(data):
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode(locale.getencoding(), errors="replace")

    return decode(proc.stdout), decode(proc.stderr), proc.returncode


def _parse_payload(stdout):
    for line in reversed(stdout.splitlines()):
        s = line.strip()
        if s.startswith("{") and '"ok"' in s:
            try:
                return json.loads(s)
            except json.JSONDecodeError:
                continue
    return None


def run(args, timeout=180):
    stdout, stderr, code = run_text(args, timeout=timeout)
    payload = _parse_payload(stdout)
    if payload is None:
        raise CliError(
            "CLI 未返回可解析结果\n"
            f"  退出码: {code}\n"
            f"  stdout: {stdout[-600:]}\n"
            f"  stderr: {stderr[-300:]}"
        )
    return payload


def version():
    stdout, _, _ = run_text(["--help"])
    m = re.search(r"JLCEDA Pro\s+([0-9]+(?:\.[0-9]+)+)", stdout)
    return m.group(1) if m else None


def version_tuple(text):
    if not text:
        return (0,)
    parts = []
    for piece in text.split("."):
        digits = re.sub(r"[^0-9].*$", "", piece)
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def doctor():
    p = run(["doctor"], timeout=60)
    return p.get("value", {})


def list_sessions():
    payload = run(["session", "list"], timeout=30)
    sessions = payload.get("value")
    if not payload.get("ok") or not isinstance(sessions, list):
        raise CliError(f"session list 失败: {payload}")
    return sessions


def matching_user_sessions(path, sessions):
    """找出打开了指定工程的 GUI 会话。

    user 会话的 path 恒为 null（实测），所以不能只比路径：优先比 path，
    其次比"标题前缀 == 工程目录名"。
    """
    target = os.path.normcase(os.path.realpath(path))
    name = os.path.basename(target.rstrip("\\/"))
    names = {name}
    stem, ext = os.path.splitext(name)
    if ext.casefold() == ".eprj3":
        names.update((stem, os.path.basename(os.path.dirname(target))))
    hits = []
    for session in sessions:
        if session.get("origin") != "user" or session.get("status") != "alive":
            continue
        if not session.get("sessionId"):
            continue
        raw = session.get("path")
        if raw:
            if os.path.normcase(os.path.realpath(raw)) == target:
                hits.append(session)
            continue
        title = (session.get("title") or "").split(" | ", 1)[0].strip()
        if title and os.path.normcase(title) in names:
            hits.append(session)
    return hits


def validate_source(path):
    payload = run(["format", "validate", "--file", path, "--max-problems", "5"], timeout=60)
    return payload.get("value") or payload

def open_session(path=None, headless=True, timeout=240):
    args = ["open"]
    if path:
        args += ["--path", path]
    if headless:
        args += ["--headless"]
    p = run(args, timeout=timeout)
    value = p.get("value") or {}
    sid = value.get("sessionId")
    if not sid:
        raise CliError(f"open 未返回 sessionId: {p}")
    return sid


def invoke(session, code_file, args=None, timeout=600):
    cmd = [
        "invoke",
        "--session", session,
        "--code-file", code_file,
        "--timeout", str(int(timeout * 1000)),
    ]
    if args is not None:
        cmd += ["--args", json.dumps(args, ensure_ascii=False)]
    p = run(cmd, timeout=timeout + 30)
    if not p.get("ok"):
        raise CliError(f"invoke 失败: {json.dumps(p.get('error'), ensure_ascii=False)}")
    value = p.get("value")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def close_session(session, *, required=False):
    try:
        payload = run(["session", "close", "--session", session], timeout=60)
        if not payload.get("ok"):
            raise CliError(f"session close 失败: {payload}")
    except Exception:
        if required:
            raise
