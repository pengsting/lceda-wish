"""标定 GND 符号的旋转：4 个角度各挂一根"向右的横线"，一次看清本体朝哪。

为什么必须标定：文档写 `rotation=0` 时地符号朝下，实测不符；而且这个结论我按文档改过两次、
按猜改过一次，都错。只有把 4 个角度同时画出来看，才能一次定死。

用法:
    python probe_rot.py
输出:
    D:\\lceda-wish\\_rot_calib.png（以及控制台里的落点坐标）
"""

import base64
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lceda_cli
import preflight

CREATE = os.path.join(HERE, "js", "create_project.js.tmpl")
PROBE = os.path.join(HERE, "js", "probe_rot.js.tmpl")
OUT_PNG = r"D:\lceda-wish\_rot_calib.png"

DESIGN = {
    "title": "preston-rot-calib",
    "lcsc": "C25804",
    "x": 300,
    "y": 320,
    "baseX": 300,
    "baseY": 280,
}


def render(path, design):
    with open(path, encoding="utf-8") as f:
        return f.read().replace("__DESIGN_JSON__", json.dumps(design, ensure_ascii=False))


def run_stage(session, template, design, timeout=420):
    fd, path = tempfile.mkstemp(suffix=".js", prefix="probe_rot_")
    os.close(fd)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(render(template, design))
        return lceda_cli.invoke(session, path, timeout=timeout)
    finally:
        os.unlink(path)


def main():
    ok, info = preflight.check()
    if not ok:
        print("环境不满足:", info)
        return 2

    root = os.path.join(os.path.expanduser("~"), "Documents", "LCEDA-Pro", "projects")
    stem = DESIGN["title"]
    title, idx = stem, 2
    while os.path.exists(os.path.join(root, title)):
        title = f"{stem}-{idx}"
        idx += 1
    design = dict(DESIGN, title=title)
    proj_path = os.path.join(root, title, title + ".eprj3")

    s1 = None
    try:
        s1 = lceda_cli.open_session(headless=True)
        run_stage(s1, CREATE, design, timeout=240)
    finally:
        if s1:
            lceda_cli.close_session(s1)

    s2 = None
    try:
        s2 = lceda_cli.open_session(path=proj_path, headless=True)
        res = run_stage(s2, PROBE, design)
    finally:
        if s2:
            lceda_cli.close_session(s2)

    if not isinstance(res, dict) or res.get("error"):
        print("探针失败:", json.dumps(res, ensure_ascii=False)[:600])
        return 3

    print(f"工程    : {title}")
    print("R1 引脚 :", json.dumps(res.get("placed"), ensure_ascii=False))
    print("\n4 根右向横线的线端（地符号锚点）：")
    for f in res.get("flags") or []:
        print(f"  rotation={f['rot']:>3}  锚点 {tuple(f['at'])}  线 {f['wire']}")

    b64 = res.get("rotB64")
    if b64:
        raw = base64.b64decode(b64)
        os.makedirs(os.path.dirname(OUT_PNG), exist_ok=True)
        with open(OUT_PNG, "wb") as f:
            f.write(raw)
        print(f"\n标定图  : {OUT_PNG}  ({len(raw)} 字节)")
        print(f"渲染区域: {res.get('rotRegion')}")
    else:
        print("\n没取到标定图:", res.get("rotErr"))
        return 3

    for z in res.get("zooms") or []:
        name = rf"D://lceda-wish//_rot_{z['rot']}.png"
        with open(name, "wb") as f:
            f.write(base64.b64decode(z["b64"]))
        print(f"  单角度图 rot={z['rot']}: {name}")

    nl = res.get("netlist") or ""
    nets = [l.strip() for l in nl.splitlines() if l.strip() and l.strip() not in ("(", ")")]
    print("\n网表前几行:", nets[:4])
    return 0


if __name__ == "__main__":
    sys.exit(main())
