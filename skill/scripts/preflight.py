"""环境自检：跑生成流程前，先确认依赖齐全。

缺什么就明确说缺什么，不把底层报错直接丢给用户。
"""

import sys

import lceda_cli


def check(verbose=True, require_endpoint=True):
    """返回 (ok, 明细列表)。明细每项为 (名称, 是否通过, 说明)。

    require_endpoint=False 用于无头会话：CLI 会自己拉起一个实例，不依赖 GUI 在线。
    （实测 2026-12-06：GUI 开着同一工程时，无头会话的图页反而激活不了、网表读空。
      所以"无头生成"必须在 GUI 关闭的状态下跑，这时端点本来就不可能连通。）
    """
    rows = []

    exe = lceda_cli.find_exe()
    rows.append(("lceda-pro 可执行文件", bool(exe), exe or "未找到"))
    if not exe:
        return False, rows

    ver = lceda_cli.version()
    ver_ok = lceda_cli.version_tuple(ver) >= lceda_cli.version_tuple(
        lceda_cli.MIN_CLIENT_VERSION
    )
    rows.append(
        (
            "客户端版本",
            ver_ok,
            f"{ver}（要求 >= {lceda_cli.MIN_CLIENT_VERSION}）",
        )
    )

    try:
        info = lceda_cli.doctor()
        connected = bool(info.get("connected"))
        if connected:
            note = "已连通"
        elif require_endpoint:
            note = "未连通，请先打开嘉立创EDA客户端"
        else:
            note = "未连通（无头模式自带实例，不需要；GUI 关闭时才能读到网表）"
        rows.append(("编辑器端点", connected or not require_endpoint, note))
        rows.append(
            (
                "版本一致性",
                bool(info.get("versionMatch")) or not require_endpoint,
                f"bridge={info.get('bridgeVersion')}",
            )
        )
    except Exception as exc:
        rows.append(("编辑器端点", not require_endpoint, f"探测失败: {exc}"))
        connected = False

    ok = all(r[1] for r in rows)
    if verbose:
        print("=== 环境自检 ===")
        for name, passed, note in rows:
            print(f"  [{'OK' if passed else 'NG'}] {name}: {note}")
    return ok, rows


def main():
    ok, _ = check()
    if not ok:
        print("\n环境不满足，先补齐上面标记 NG 的项。")
        return 1
    print("\n环境就绪。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
