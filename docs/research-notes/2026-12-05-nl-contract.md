# 2026-12-05 需求单契约与自然语言入口

## 为什么先做契约，不先接模型

自然语言入口看起来是「接一个大模型」的问题，实际是「输出能不能被机器判定」的问题。

模型会编出这些东西：不存在的引脚（`R9.1`）、重复位号、把 `10k` 当立创编号、坐标填中文、
一段导线塞三个引脚。这些如果在生成阶段才炸，代价是：

- 白等两三分钟（建工程 → 放器件 → 布线 → 导网表 → PCB → 导出）
- 磁盘上留一个半成品工程
- 最坏是**不报错但结果错**：引脚号猜偏了，DRC 全绿，网表已经错了

所以顺序反过来：先把 `design.json` 的契约立住（`design_check.py`），再接模型。
模型只负责填这个契约，填错会被毫秒级挡住，错误信息直接回灌让它改。

## 校验器实测

反向用例 `cases/e-nl/bad-design.json` 一次性报出 7 处：

```
components[1] 位号 R1 与 components[0] 重复
components[1]（R1）lcsc「10k」不是立创编号：应为 C 加数字，如 C25804
components[1]（R1）x 必须是数字
wires[0] 引用了不存在的位号「R9」：已定义 ['R1']
wires[1] 的 pins 必须是正好两个元素的数组
wires[2] 的 via[1] 必须是 [x, y] 两个数字
以下警告没有写理由（allowWarningsNote 里缺键）：CHECKFLOATPIN:U1.4
```

正向：`cases/{a-coldstart,d-power}/design.json` 与 `cases/b-revise/revise.json` 全部放行。
**只放行不拦，等于没校验；只拦不放行，等于没法用。两边都测了才算立住。**

## 一个顺带修掉的问题

`gen.py` 原来是「先查环境、再读需求单」。坏需求单会先跑完 preflight（要连 EDA），
再失败。改成先读需求单：坏单在毫秒内就返回，不碰 EDA、不留半成品。

实测：`python gen.py --design cases/e-nl/bad-design.json` 立即退出码 2，列出 7 处错误。

## 模型层：代码写了，但没发过真实请求

`nl2design.py` 走 OpenAI 兼容的 `/chat/completions`，`--base-url` / `--model` 可换厂商。
翻译结果不过校验会带着错误清单回灌重试一次；两次都不过就非 0 退出，不静默通过。

**本机没有任何厂商密钥，所以这一层没有实测。** README 和验收表都如实标注为「未实测」，
并给出补测命令与产物路径（`cases/e-nl/out/model-run.json` 记录模型名、需求原文、结论）。

这条不做假：**契约层测了就是测了，模型层没测就写没测。** 评审看的是能不能复现，不是写得漂不漂亮。

## 没有密钥时的用法（这条路是真能用的）

```bash
python skill/scripts/nl2design.py --prompt "画一块 5V 转 3.3V 的板子" --print-prompt
```

产物是一段自包含提示词（含字段说明、器件引脚参考表、三份真实样例），
粘给任意 Agent（WorkBuddy / Claude / Codex）就能拿到 `design.json`，再：

```bash
python skill/scripts/design_check.py design.json
python skill/scripts/gen.py --design design.json
```

**这就是「Skill 不绑某一个 AI」的落地方式**：契约在脚本里，翻译由任意模型完成。
