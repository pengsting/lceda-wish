"""自然语言 -> 需求单（design.json）。

两种用法：

1) 有模型接口（OpenAI 兼容）时自动翻译：
       set OPENAI_API_KEY=sk-xxxx
       python nl2design.py --prompt "画一块 5V 转 3.3V 的板子，LDO 用 ME6211" -o design.json
   可用 --model / --base-url 指定厂商与模型，默认 gpt-4o-mini + api.openai.com。

2) 没有接口时只生成提示词，交给任意 Agent（WorkBuddy / Claude / Codex）去翻译：
       python nl2design.py --prompt "..." --print-prompt
   产物是一段可直接粘贴的完整提示词，Agent 照着输出 design.json，
   再用 design_check.py 校验。

两种路径的产物都要过 design_check，校验不通过则把错误回灌给模型重试一次。
翻译失败不会静默通过：脚本退出码非 0，错误原样列出。
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import design_check

DEFAULT_MODEL = "gpt-4o-mini"
DEFAULT_BASE = "https://api.openai.com/v1"

CONTRACT = """你是硬件工程师，负责把一句话需求翻译成嘉立创EDA的生成需求单（design.json）。

只输出一个 JSON 对象，不要任何解释文字、不要 markdown 代码块围栏。

字段（除标注可选外都是必填）：
- title: string，英文短横线命名，如 5v-to-3v3-ldo（不要中文、不要空格）
- description: string，一句话说明这块板子做什么
- components: array，每个元素：
    designator: string 位号，如 U1 / R1 / C1 / D1，同类按 1,2,3 递增，不得重复
    lcsc: string 立创编号，形如 C25804（必须是真实存在的编号，不确定就用下面参考值）
    x, y: number 器件锚点坐标，单位与参考样例一致（建议 200~600 区间，按 100 的倍数排开）
- wires: array，每个元素是**一段两引脚连接**：
    pins: [string, string]，格式 位号.引脚号，如 ["U1.1","C1.1"]
    net: string 网络名，同名即同网；电源用 VBUS / +3V3 / +5V / GND，信号用含义名
    via: 可选，坐标数组 [[x,y],...] 折点。当两个引脚之间夹着别的引脚时**必须**给折点绕开，
         否则导线会从中间引脚穿过造成短路
- board: 可选 { "marginX": number, "marginY": number }，板框相对器件的余量，单位 mm，默认 15
- allowWarnings: 可选，string 数组，格式 "规则码:位号.引脚号"，例如 "CHECKFLOATPIN:U1.4"
- allowWarningsNote: 可选，对象，规则码 -> 中文理由。**给了 allowWarnings 就必须给理由**，
                    要求说明为什么这条警告是设计本意

硬性约束：
1. 引脚号必须来自器件真实定义，不能按左右顺序猜。常见器件参考：
   - 0603 电阻 C25804：引脚 1、2
   - 0603 LED C2286：1 = 阳极 A，2 = 阴极 K
   - ME6211C33M5G-N（SOT-23-5）C82942：1 VIN，2 VSS(GND)，3 CE，4 NC，5 VOUT
   - 100nF 0603 C14663：1、2
   - 10uF 0603 C15850：1、2
2. 每个网络至少要有一段导线，孤立器件要被指出或连上。
3. 不要输出 EDA 里的网络标签/电源符号，本版本只支持「器件 + 导线 + 网络名」。
4. 不要发明器件：只能用上面参考值或你确知存在的立创编号。

参考样例（完整、可直接照结构写）：
{samples}

现在把这条需求翻译成 design.json：
{request}
"""


def load_samples(limit=3):
    """从 cases 里摘真实需求单当少样本示例，避免提示词与实际格式漂移。"""
    root = os.path.abspath(os.path.join(HERE, "..", ".."))
    picks = [
        os.path.join(root, "cases", "a-coldstart", "design.json"),
        os.path.join(root, "cases", "d-power", "design.json"),
        os.path.join(root, "cases", "b-revise", "revise.json"),
    ]
    out = []
    for p in picks[:limit]:
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        d.pop("faults", None)
        out.append(json.dumps(d, ensure_ascii=False, indent=2))
    return "\n\n".join(out) if out else "（无样例，按字段说明生成）"


def build_prompt(request, samples=None):
    return CONTRACT.replace("{samples}", samples or load_samples()).replace("{request}", request)


def extract_json(text):
    """模型常见输出：裸 JSON / ```json 围栏 / 前后带废话。取第一个平衡的 {...}。"""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("```", 2)[1]
        if t.lstrip().lower().startswith("json"):
            t = t.lstrip()[4:]
    start = t.find("{")
    if start < 0:
        raise ValueError("模型输出里找不到 JSON 对象")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(t)):
        ch = t[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return t[start:i + 1]
    raise ValueError("模型输出的 JSON 括号不闭合")


def call_model(prompt, model, base_url, api_key, timeout=120):
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {api_key}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def translate(request, model, base_url, api_key, repairs=1):
    prompt = build_prompt(request)
    raw = call_model(prompt, model, base_url, api_key)
    for attempt in range(repairs + 1):
        try:
            design = json.loads(extract_json(raw))
        except Exception as exc:
            if attempt == repairs:
                raise SystemExit(f"模型输出无法解析为 JSON：{exc}\n原始输出前 400 字：{raw[:400]}")
            raw = call_model(
                prompt + f"\n\n上一次的输出不是合法 JSON（{exc}）。只输出 JSON 对象。",
                model, base_url, api_key)
            continue

        errors, warnings, _ = design_check.validate(design)
        if not errors:
            return design, warnings
        if attempt == repairs:
            raise SystemExit(
                "翻译结果未通过校验（" + str(len(errors)) + " 处），已重试仍失败：\n  - "
                + "\n  - ".join(errors))
        raw = call_model(
            prompt + "\n\n上一次的输出有以下错误，请逐条修正后重新输出完整 JSON：\n  - "
            + "\n  - ".join(errors),
            model, base_url, api_key)
    raise SystemExit("翻译失败")


def main():
    ap = argparse.ArgumentParser(description="自然语言 -> 需求单 design.json")
    ap.add_argument("--prompt", required=True, help="一句话需求，中文即可")
    ap.add_argument("-o", "--out", default="design.json", help="输出文件")
    ap.add_argument("--model", default=os.environ.get("OPENAI_MODEL", DEFAULT_MODEL))
    ap.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", DEFAULT_BASE))
    ap.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--print-prompt", action="store_true",
                    help="只输出提示词，不调模型（交给任意 Agent 翻译）")
    args = ap.parse_args()

    if args.print_prompt or not args.api_key:
        prompt = build_prompt(args.prompt)
        path = os.path.splitext(args.out)[0] + ".prompt.txt"
        with open(path, "w", encoding="utf-8") as f:
            f.write(prompt)
        print(prompt)
        print(f"\n[提示词已写入 {path}]", file=sys.stderr)
        if not args.api_key:
            print(
                "\n未检测到 OPENAI_API_KEY，只生成了提示词，没有调用模型。\n"
                "两条路：\n"
                "  1) 把上面的提示词粘给任意 Agent，让它输出 design.json，再跑：\n"
                f"       python design_check.py {args.out}\n"
                "  2) 配好接口后重跑：\n"
                "       set OPENAI_API_KEY=sk-xxx\n"
                f"       python nl2design.py --prompt \"{args.prompt}\" -o {args.out}",
                file=sys.stderr)
            return 2
        return 0

    try:
        design, warnings = translate(args.prompt, args.model, args.base_url, args.api_key)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        print(f"接口返回 {exc.code}：{detail}", file=sys.stderr)
        return 2
    except urllib.error.URLError as exc:
        print(f"连不上 {args.base_url}：{exc.reason}", file=sys.stderr)
        return 2

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(design, f, ensure_ascii=False, indent=2)

    for w in warnings:
        print(f"[提醒] {w}")
    print(f"模型    : {args.model}")
    print(f"需求    : {args.prompt}")
    print(f"工程名  : {design.get('title')}")
    print(f"器件    : {len(design.get('components') or [])}")
    print(f"导线    : {len(design.get('wires') or [])}")
    print(f"已写入  : {args.out}")
    print("下一步  : python gen.py --design " + args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
