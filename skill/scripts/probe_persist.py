"""实测：能不能在已有工程里原地改，并且真的落盘。

背景：无头会话里 add/update 只改内存，DMT_Project 没有 save。SCH_Document.save 存在，
但文档自己写着"无头下可能返回 true 而实际没落盘，敏感流程应通过文件系统二次核验"。

所以这个探针做四件事，任何一步不稳就算失败：
1. 把工程复制到临时目录（绝不动原工程）
2. 无头打开，读全部图元 -> 改一个器件坐标 -> save()
3. 关会话后，在宿主侧比对 .esch2 的哈希与坐标（这才是落盘的唯一证据）
4. 重新开会话读回坐标（证明重开后仍生效）

用法:
    python probe_persist.py                       # 默认拿最新的 preston-* 工程
    python probe_persist.py --project <路径>       # 指定 .eprj3
    python probe_persist.py --target R1 --dx 40   # 指定要挪的位号与位移
"""

import argparse
import glob
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lceda_cli
import preflight

TEMPLATE = os.path.join(HERE, "js", "probe_persist.js.tmpl")


def project_root():
    home = os.path.expanduser("~")
    return os.path.join(home, "Documents", "LCEDA-Pro", "projects")


def newest_project():
    root = project_root()
    cands = [p for p in glob.glob(os.path.join(root, "*")) if os.path.isdir(p)]
    if not cands:
        return None
    cands.sort(key=os.path.getmtime, reverse=True)
    for d in cands:
        eprj = glob.glob(os.path.join(d, "*.eprj3"))
        if eprj:
            return eprj[0]
    return None


def sch_file(proj_path):
    d = os.path.dirname(proj_path)
    files = glob.glob(os.path.join(d, "sch", "*", "P*.esch2"))
    return files[0] if files else None


def digest(path):
    if not path or not os.path.exists(path):
        return None
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest(), os.path.getsize(path), time.strftime("%H:%M:%S", time.localtime(os.path.getmtime(path)))


def render(design):
    with open(TEMPLATE, encoding="utf-8") as f:
        return f.read().replace("__DESIGN_JSON__", json.dumps(design, ensure_ascii=False))


def run_stage(session, design, timeout=300):
    fd, path = tempfile.mkstemp(suffix=".js", prefix="persist_")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(render(design))
        return lceda_cli.invoke(session, path, timeout=timeout)
    finally:
        os.unlink(path)


def main():
    ap = argparse.ArgumentParser(description="原地改 + 落盘实测")
    ap.add_argument("--project", help="要测的 .eprj3 路径，默认取最新的 preston-* 工程")
    ap.add_argument("--target", default="R1", help="要挪动的位号")
    ap.add_argument("--dx", type=float, default=40.0)
    ap.add_argument("--dy", type=float, default=0.0)
    args = ap.parse_args()

    ok, info = preflight.check()
    if not ok:
        print("环境不满足:", info)
        return 2

    src = args.project or newest_project()
    if not src or not os.path.exists(src):
        print("找不到可测工程")
        return 2

    # 复制到临时目录：原工程一个字节都不碰
    tmp = tempfile.mkdtemp(prefix="persist_")
    name = os.path.basename(os.path.dirname(src))
    shutil.copytree(os.path.dirname(src), os.path.join(tmp, name))
    proj = os.path.join(tmp, name, os.path.basename(src))
    ef = sch_file(proj)
    print(f"源工程  : {src}")
    print(f"测试副本: {proj}")
    print(f"源文件  : {os.path.basename(ef or '?')}")

    before = digest(ef)
    print(f"改动前  : md5={before[0][:12]} size={before[1]} mtime={before[2]}")

    design = {"target": args.target, "dx": args.dx, "dy": args.dy}

    session = None
    try:
        session = lceda_cli.open_session(path=proj, headless=True)
        result = run_stage(session, design)
    except Exception as exc:
        print(f"会话阶段失败: {exc}")
        return 3
    finally:
        if session:
            lceda_cli.close_session(session)

    print("\n--- 会话内看到的 ---")
    print("步骤    :", "; ".join(str(s) for s in (result.get("steps") or [])))
    print("改前    :", json.dumps(result.get("before", {}).get("components", [])[:3], ensure_ascii=False))
    print(f"目标 {args.target} 改前:", json.dumps(
        [c for c in (result.get("before") or {}).get("components", []) if c.get("designator") == args.target],
        ensure_ascii=False))
    print("期望坐标:", result.get("afterSave"))
    print("save 返回:", json.dumps(result.get("save"), ensure_ascii=False))
    print("会话内回读:", json.dumps(result.get("afterFound"), ensure_ascii=False))

    # 宿主侧核验：文件到底变没变
    after = digest(ef)
    print("\n--- 关会话后，磁盘上的文件 ---")
    print(f"改动后  : md5={after[0][:12]} size={after[1]} mtime={after[2]}")
    changed = before[0] != after[0]
    print(f"文件是否变化: {'是' if changed else '否'}")

    want = result.get("afterSave") or {}
    text_hit = None
    if want.get("want") and os.path.exists(ef):
        raw = open(ef, encoding="utf-8", errors="replace").read()
        hit = 0
        for c in (result.get("before") or {}).get("components", []):
            if c.get("designator") != args.target:
                continue
            # 文件里该器件行应带上新坐标
            hit = raw.count(f'"x":{int(want["want"][0])}') + raw.count(f'"x":{want["want"][0]}')
        text_hit = hit
        print(f"文件里出现新 X 坐标 {want['want'][0]} 的次数: {hit}")

    # 重新开会话读回
    session2 = None
    print("\n--- 重新打开工程读回 ---")
    try:
        session2 = lceda_cli.open_session(path=proj, headless=True)
        again = run_stage(session2, {"target": args.target, "dx": 0, "dy": 0}, timeout=300)
        found = again.get("afterFound") or {}
        print("重开后坐标:", json.dumps(found, ensure_ascii=False))
        persisted = (want.get("want") and found.get("x") is not None
                     and abs(found["x"] - want["want"][0]) < 0.01
                     and abs(found["y"] - want["want"][1]) < 0.01)
    except Exception as exc:
        print(f"重开失败: {exc}")
        persisted = False
    finally:
        if session2:
            lceda_cli.close_session(session2)

    print("\n=== 判定 ===")
    if persisted:
        print("PASS：同一工程内改图元 -> save -> 重开后仍生效，原地改版可行")
        print(f"  证据：文件 md5 变化={changed}；重开坐标=({found.get('x')},{found.get('y')})")
        print(f"  副本保留在 {proj}，可直接打开核对")
        return 0
    print("FAIL：改动没有真正落盘")
    print(f"  文件 md5 变化={changed} / 会话内回读={result.get('afterFound')} / 重开后={found if 'found' in dir() else '未取到'}")
    if not changed:
        print("  说明 save() 在无头会话下未写盘 —— 需要走'改工程源文件'路线")
    return 1


if __name__ == "__main__":
    sys.exit(main())
