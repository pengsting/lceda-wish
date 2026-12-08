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

只输出一个 JSON 对象，不要在 JSON 外输出解释或 Markdown 围栏。

先判断需求是否齐备。遇到会影响选型或连线的未知项，输出
{"needsInput": ["问题一", "问题二"]}，一次列出所有仍需用户决定的问题。
按设计适用范围确认用途、输入来源和电压范围、各输出电压与持续/峰值负载、
主控与接口、端子/连接器参数，以及影响选型的板框或装配约束。
复用用户已经给出的答案，不重复提问。小型单功能电路无需回答与其无关的整板问题。
用户可以指定型号或委托选型。委托时依据实际约束与已核实的器件资料选择；
如果缺少决定性规格、引脚证据或库料号，列出待确认项，不提交可生成的设计。
改版输入若缺少基线或授权范围，先索取缺少的资料。

凡本次新增、选型或替换的 IC（含用户指定），先读实际制造商、完整料号及封装对应的原厂数据手册。
用订购表、引脚表、工作条件和典型应用图推导连线，并核对库脚号和焊盘；记录来源、页码或图表、
适用条件与改动理由。原厂没有典型图时可依据其引脚及连接说明设计。只知道料号、产品网址或样例脚号时不能生成。
无网页或文件读取能力的模型只能使用输入内已核实的数据手册摘录或逐颗查核记录；缺资料时用 needsInput
索取对应的引脚表、工作规格和应用图／连接说明。不要补写不存在的查核记录，也不要为用户擅自换芯片。

需求齐备时输出符合下列约定的 design.json。

所有独立子电路采用连续正交实线连接相邻元件。先画内部拓扑、去耦、反馈与回流，再安排输入、输出、
供电和跨区讯号的网标。禁止用同名短线代替区内元件之间的直连。线路拥挤时先重排元件或规划分页。
接口和处理芯片分区时将端接及保护直接接到接口、去耦直接接到芯片。跨区网标放在两区接口线上。

字段（除标注可选外都是必填）：
- title: string，英文短横线命名，如 5v-to-3v3-ldo（不要中文、不要空格）
- description: string，一句话说明这块板子做什么
- components: array，每个元素：
    designator: string 位号，如 U1 / R1 / C1 / D1，同类按 1,2,3 递增，不得重复
    lcsc: string 立创编号，形如 C25804（必须是真实存在且符合本次需求的编号）
    x, y: number 器件锚点坐标，单位与参考样例一致（建议 200~600 区间，按 100 的倍数排开）
    pinStubLength: 可选，用于 pin-labels 模式的该器件所有网标引线长度（5 的正整数倍）
- wiringStyle: 可选 "pin-labels"；结合等长网标引线和区内直连，缺省使用常规导线。
- pinStubLength: 可选，pin-labels 模式下的全图默认网标引线长度（缺省 45）。
- wires: array，常规导线每项是一段两引脚连接；pin-labels 每项列出该网的全部引脚：
    pins: [string, string]，格式 位号.引脚号，如 ["U1.1","C1.1"]
    net: string 网络名，同名即同网；电源用 VBUS / +3V3 / +5V / GND，信号用含义名
    via: 可选，坐标数组 [[x,y],...] 折点。当两个引脚之间夹着别的引脚时**必须**给折点绕开，
         否则导线会从中间引脚穿过造成短路
    routes: 仅 pin-labels 模式可用，数组内每条路径列出至少两个点，格式为 pins 内的引脚引用或 [x,y]。
        一条路径画一条连续正交导线。支线接到此前的同网导线上；routes 覆盖的引脚用直连，其他引脚用等长网标引线。
    routeLabel: 可选。内部节点填 false；接口节点用 [x,y] 把网标放到导线上的边界位置。
- schematicBlocks: 可选数组，用于按本次电路功能画出可读的分区。每项包含 title（功能名）、note（一行用途说明）、
    bounds: [minX, minY, maxX, maxY]（Y 朝上）以及 components（该区的位号数组）。
    复杂整板优先分区。框之间留白；每框上方为文字留约 66 单位，区内器件、引脚和引线均须避开文字。
    按需求确定标题与分区内容，输出语言遵从用户要求。
- schematicPaper: 可选横向图纸规格 A4 / A3 / A2 / A1 / A0，按所有分区及边距确定。
- board: 可选 { "marginX": number, "marginY": number }，板框相对器件的余量，单位 mm，默认 15
- allowWarnings: 可选，string 数组，格式 "规则码:位号.引脚号"，例如 "CHECKFLOATPIN:U1.4"
- allowWarningsNote: 可选，对象，规则码 -> 中文理由。**给了 allowWarnings 就必须给理由**，
                    要求说明为什么这条警告是设计本意

硬性约束：
1. 引脚号必须来自器件真实定义，不能按左右顺序猜。常见器件参考：
   - 0603 电阻 C25804：引脚 1、2
   - 0603 LED C2286：1 = 阳极 A，2 = 阴极 K
   - 100nF 0603 C14663：1、2
   - 10uF 0603 C15850：1、2
2. 每个网络至少要有一段导线，孤立器件要被指出或连上。
3. 不要输出 EDA 里的网络标签/电源符号，本版本只支持「器件 + 导线 + 网络名」。
4. 参考器件和样例仅供理解字段和引脚格式。不得因为缺少型号就代入样例器件。

参考样例（完整、可直接照结构写）：
{samples}

请就以下输入返回待确认问题，或在需求完整时返回 design.json：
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


class NeedsInput(Exception):
    def __init__(self, questions):
        self.questions = questions
        super().__init__("设计需求需要确认")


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

        questions = design.get("needsInput")
        if isinstance(questions, list) and questions and all(
            isinstance(question, str) and question.strip() for question in questions
        ):
            raise NeedsInput([question.strip() for question in questions])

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


def ensure_parent(path):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)


def probe_models(base_url, api_key, timeout=20):
    """只查 /models：验证 endpoint 可达、密钥有效、能用哪些模型。不消耗 token。"""
    url = base_url.rstrip("/") + "/models"
    req = urllib.request.Request(url, method="GET")
    req.add_header("Authorization", f"Bearer {api_key}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    ap = argparse.ArgumentParser(description="自然语言 -> 需求单 design.json")
    ap.add_argument("--prompt", help="一句话需求，中文即可（--probe 时可省略）")
    ap.add_argument("-o", "--out", default="design.json", help="输出文件")
    ap.add_argument("--model", default=os.environ.get("OPENAI_MODEL", DEFAULT_MODEL))
    ap.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", DEFAULT_BASE))
    ap.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""))
    ap.add_argument("--print-prompt", action="store_true",
                    help="只输出提示词，不调模型（交给任意 Agent 翻译）")
    ap.add_argument("--probe", action="store_true",
                    help="只探测接口与可用模型，不生成需求单、不消耗 token")
    args = ap.parse_args()

    if args.probe:
        if not args.api_key:
            print("--probe 需要 --api-key 或 OPENAI_API_KEY", file=sys.stderr)
            return 2
        try:
            data = probe_models(args.base_url, args.api_key)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            print(f"接口返回 {exc.code}：{detail}", file=sys.stderr)
            return 2
        except urllib.error.URLError as exc:
            print(f"连不上 {args.base_url}：{exc.reason}", file=sys.stderr)
            return 2

        models = data.get("data") or []
        record = {
            "base_url": args.base_url,
            "status": "ok",
            "models": [{"id": m.get("id"), "name": m.get("name"),
                        "context_window": m.get("context_window")} for m in models],
        }
        print(f"接口    : {args.base_url}   可达")
        print(f"可用模型: {len(models)}")
        for m in record["models"]:
            label = m.get("name") or ""
            print(f"  {m['id']:<24} {label}")
        chosen = next((m for m in record["models"] if m["id"] == args.model), None)
        if chosen:
            print(f"\n当前选定: {args.model}（{chosen.get('name') or ''}）")
        else:
            print(f"\n注意: 选定的 {args.model} 不在列表里，用 --model 换一个")
        path = os.path.join(os.path.dirname(args.out) or ".", "model-probe.json")
        ensure_parent(path)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False, indent=2)
        print(f"记录已写入: {path}")
        return 0

    if not args.prompt:
        print("缺少 --prompt", file=sys.stderr)
        return 2

    if args.print_prompt or not args.api_key:
        prompt = build_prompt(args.prompt)
        path = os.path.splitext(args.out)[0] + ".prompt.txt"
        ensure_parent(path)
        with open(path, "w", encoding="utf-8") as f:
            f.write(prompt)
        print(prompt)
        print(f"\n[提示词已写入 {path}]", file=sys.stderr)

        if args.print_prompt:
            # 显式要提示词：这就是要的东西，退出码 0，不要吓到调用方
            print(
                "下一步：由你自己（Agent）按上面提示词输出 "
                f"{args.out}，再跑 python design_check.py {args.out}",
                file=sys.stderr)
            return 0

        print(
            "\n未配置 OPENAI_API_KEY，只生成了提示词，没有调用模型。\n"
            "这不算失败——你本身就是模型，直接按提示词输出 design.json 即可：\n"
            f"  python design_check.py {args.out}      # 校验\n"
            f"  python gen.py --design {args.out}      # 生成\n"
            "想改成脚本直连厂商接口，再配 OPENAI_API_KEY / OPENAI_BASE_URL / OPENAI_MODEL。",
            file=sys.stderr)
        return 2

    try:
        design, warnings = translate(args.prompt, args.model, args.base_url, args.api_key)
    except NeedsInput as exc:
        print(json.dumps({"needsInput": exc.questions}, ensure_ascii=False, indent=2))
        return 3
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        print(f"接口返回 {exc.code}：{detail}", file=sys.stderr)
        if exc.code == 402:
            print(
                "→ 402 是账户余额不足，不是代码问题。充值后再跑，或用 --print-prompt 走"
                "「任意 Agent 翻译」那条路。",
                file=sys.stderr)
        elif exc.code in (401, 403):
            print("→ 密钥无效或无权限，检查 OPENAI_API_KEY 与 OPENAI_BASE_URL 是否配套。",
                  file=sys.stderr)
        elif exc.code == 404:
            print("→ 模型名不对。先跑 --probe 看可用模型列表。", file=sys.stderr)
        return 2
    except urllib.error.URLError as exc:
        print(f"连不上 {args.base_url}：{exc.reason}", file=sys.stderr)
        return 2

    ensure_parent(args.out)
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
