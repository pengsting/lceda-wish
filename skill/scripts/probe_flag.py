"""实测网络符号（net flag）的锚点与旋转语义。

为什么单独测：电源/地符号是"不拉长线"画法的前提，但 addNetFlag 的 x/y 到底指
符号的哪个点、rotation 0/180 分别贴哪一侧，文档只说"电源朝上、地朝下"，没说锚点
是不是引脚点。这个搞错，生成的图会出现"符号悬空、引脚没连上"的假连接。

用法:
    python probe_flag.py
"""

import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lceda_cli
import preflight

TEMPLATE = os.path.join(HERE, "js", "probe_flag.js.tmpl")
CREATE = os.path.join(HERE, "js", "create_project.js.tmpl")

DESIGN = {
    "title": "preston-flag-probe",
    "components": [
        {"designator": "R1", "lcsc": "C25804", "x": 300, "y": 200},
        {"designator": "C1", "lcsc": "C14663", "x": 300, "y": 300},
    ],
}


def render(path, design):
    with open(path, encoding="utf-8") as f:
        tpl = f.read()
    return tpl.replace("__DESIGN_JSON__", json.dumps(design, ensure_ascii=False))


def run(session, template, design, timeout):
    fd, path = tempfile.mkstemp(suffix=".js", prefix="probe_")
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
        print("环境不满足", info)
        return 2

    root = os.path.join(os.path.expanduser("~"), "Documents", "LCEDA-Pro", "projects")
    stem = DESIGN["title"]
    title, idx = stem, 2
    while os.path.exists(os.path.join(root, title)):
        title = f"{stem}-{idx}"
        idx += 1
    design = dict(DESIGN, title=title)
    proj_path = os.path.join(root, title, title + ".eprj3")

    s1 = lceda_cli.open_session(headless=True)
    try:
        run(s1, CREATE, design, 180)
    finally:
        lceda_cli.close_session(s1)

    for _ in range(30):
        if os.path.exists(proj_path):
            break
        time.sleep(1)
    if not os.path.exists(proj_path):
        print("工程未落盘")
        return 3

    s2 = lceda_cli.open_session(path=proj_path, headless=True)
    try:
        res = run(s2, TEMPLATE, design, 300)
    finally:
        lceda_cli.close_session(s2)

    print("工程:", title)
    print("\n引脚坐标:")
    for ref, p in res.get("pins", {}).items():
        print(f"  {ref:<6} ({p['x']}, {p['y']})")

    print("\n符号放置:")
    for f in res.get("flags", []):
        print(f"  {f.get('ref'):<5} {f.get('type'):<7} rot={f.get('rotation'):<4} "
              f"ok={f.get('ok')} id={f.get('primitiveId')} err={f.get('error')}")
        own = f.get("ownPins")
        if own:
            for q in own:
                print(f"        自身引脚 {q.get('pinNumber')} @ ({q.get('x')}, {q.get('y')})")

    print("\n自动命名的导线:", res.get("autoWires"))

    nl = res.get("netlist") or ""
    print("\n网表网络段:")
    lines = nl.splitlines()
    inside, shown = False, []
    for ln in lines:
        t = ln.strip()
        if t == "(":
            inside = True
        if inside:
            shown.append(ln)
        if t == ")" and inside:
            inside = False
    print("\n".join(shown) if shown else "(没有任何网络 → 引脚之间没连上)")

    print("\n原理图 DRC:", res.get("drc"))
    for it in res.get("drcItems") or []:
        print(f"  {it.get('type')} {it.get('rule')} {it.get('prims')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
