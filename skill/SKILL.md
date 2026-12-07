---
name: lceda-wish
description: 通过嘉立创EDA专业版命令行（lceda-pro）从需求单生成可编辑的 .eprj3 工程，并在**已有工程上原地改图**（不新建、不重画），以及做增量改版与 DRC 闭环收敛。当用户明确要求用嘉立创 EDA 执行生成、原地改图、网表导出或 DRC 修复时使用。API 查询参阅 references/lceda-api.md。
---

# lceda-wish 使用说明

用一句需求描述生成嘉立创EDA专业版工程；工程建好之后，**所有修改都在同一张图上原地改**。当前覆盖：**原理图生成（器件 + 导线 + 网表 + 网标/符号）、原地改图、PCB 导入与制造文件导出、增量改版、DRC 闭环收敛**。

本说明使用简体中文，回复使用用户指定的语言。仅查询 API 时可查 `easyeda-api`；仅审查设计与制造流程时可参考 `jlcpcb-ai-engineer`，其繁体中文预设只适用于该 Skill 的默认沟通。需要通过本机 CLI 实际改图时使用本 Skill。

本机源码目录为 `D:/lceda-wish`。运行仓库用例时从这个目录执行。

## 工程状态与证据

- 修改前记录基准工程、图页和修订依据，列出受影响的位号、网络与区域。按局部属性、连通性、子系统、全局四级选择最小改动范围。全局重画须得到用户明确同意。
- 优先使用原地补丁。局部重绘后比较图元 ID、坐标、旋转、线路、标签和网表。保存前后证据，差异超出授权范围时停止交付并按回滚流程处理。
- 事实标记为 verified（实际运行或测量）、derived（从给定约束或规范推得）、unverified（仍需验证）。记录工具结果和测试覆盖范围。
- 按 CONCEPT → IR_READY → EDA_DRAFT → ENGINEERING_REVIEW → MANUFACTURING_CANDIDATE → RELEASED 推进。依次确认需求、通过需求单校验、验证 EDA 输出与网表、完成人工工程审查、完成制造检查并获得发布确认。ERC/DRC 结果只作为相应工具检查的证据。

## 前置条件

用户机器上必须有嘉立创EDA专业版客户端（4.1.94 及以上），已激活，运行模式为半离线。

先跑自检，不要跳过：

```bash
python scripts/preflight.py
```

四项全 `OK` 才继续。任何一项 `NG`，按提示补齐后重跑——环境不全就往下执行，会得到看不懂的报错。

## 生成流程

1. 把用户的一句话需求写成需求单 JSON：

```json
{
  "title": "led-indicator",
  "description": "一句话说明这块板是干什么的",
  "components": [
    { "designator": "R1", "lcsc": "C25804", "x": 300, "y": 200 },
    { "designator": "D1", "lcsc": "C2286", "x": 300, "y": 300 }
  ],
  "wires": [
    { "pins": ["R1.1", "D1.2"], "net": "LED_K" },
    { "pins": ["R1.2", "D1.1"], "net": "LED_A" }
  ]
}
```

**写完先校验，再生成**（毫秒级，不启动 EDA）：

```bash
python scripts/design_check.py design.json
```

报错会指到具体字段（哪一位号重复、哪个引脚不存在、哪个 via 格式不对）。改完再往下走，
不要把错的需求单丢给 `gen.py` —— 那会白等两三分钟并留一个半成品工程。

2. 执行生成：

```bash
python scripts/gen.py --design design.json --report out/report.json
```

3. 看最后一行判定。`PASS` 才算成功；`FAIL` 会列出具体问题（哪条网络缺引脚、DRC 剩几条）。

## 自然语言入口

用户说的通常是「画一块 5V 转 3.3V 的板子，LDO 用 ME6211」这种话，不是 JSON。
**翻译由你（Agent）完成——你本身就是模型，不需要任何外部密钥，用户不需要充值。**

| 姿态 | 需要密钥/付费 | 谁做翻译 | 什么时候用 |
|---|---|---|---|
| **A（默认）你自己翻译** | 不需要 | 你 | 交互式使用，绝大多数情况 |
| B 脚本直连厂商接口 | 需要，按量计费 | 厂商模型 | 无人值守、批量生成 |
| C 人按契约手写 | 不需要 | 人 | 调试、评审想亲手验契约 |

### A. 你自己翻译（默认走这条）

```bash
# 取提示词：里面有字段契约、器件引脚参考、三份真实样例
python scripts/nl2design.py --prompt "画一块 5V 转 3.3V 的板子" --print-prompt
```

然后你直接输出 `design.json`，再校验、再生成：

```bash
python scripts/design_check.py design.json
python scripts/gen.py --design design.json
```

**不要因为「没配 API Key」就告诉用户做不了。** 密钥是可选加速，不是前置条件。

### B. 脚本直连厂商接口（可选）

只有在需要「不经过 Agent、一条命令跑完」时才用。配置见 `../demo/model.env.example`。

```bash
python scripts/nl2design.py --prompt "画一块 5V 转 3.3V 的板子" -o design.json
```

### C. 手写

契约见 `references/design-schema.md`，写完同样跑 `design_check.py`。

翻译时守四条，做不到就直说做不到，不要硬编：

1. **引脚号必须来自器件真实定义**，不能按左右顺序猜（LED 的 1 脚是阳极，电阻的 1 脚在左边，两者相反）。
2. **立创编号必须是真实存在的**，不确定就问用户或用参考表里的。
3. **两引脚之间夹着别的引脚时给 `via` 折点**，否则导线穿脚短路，而 DRC 不一定报。
4. **编不出可用的需求单时，把缺什么告诉用户**（例如「ME6211 的封装库里没有」），不要为了凑出结果去减需求。

**网络名随便取**（`LED_A`、`+3V3`、`NET1` 都行），校验只看连通性不看名字，不要为了「名字好看」反复改。

## 增量改版

用户说「加一路 LED」「再并一颗电容」这类**在已有设计上追加**的请求，走改版流程，不要重新画一遍。

1. 先有基线账本（首次生成时用 `--ledger` 存下来）：

```bash
python scripts/gen.py --design base.json --ledger out/ledger.base.json --report out/report.base.json
```

2. 写出改版需求单：**基线内容原样保留**，末尾追加新器件与新网络。要在原有网络上加引脚、或要挪动原有器件，必须在 `revise` 块里显式解锁，否则会被拦下：

```json
{
  "title": "led-indicator",
  "revise": { "unlockComponents": [], "unlockNets": [] },
  "components": [ "...基线全部器件...", { "designator": "R2", "lcsc": "C25804", "x": 300, "y": 400 } ],
  "wires": [ "...基线全部网络...", { "pins": ["R2.1", "D2.2"], "net": "LED_K2" } ]
}
```

3. 一条命令跑完基线与改版并比对：

```bash
python scripts/revise.py --base base.json --revise revise.json --out out
```

判定规则（全部机器可判）：锁定器件的 `(Unique ID, 立创编号, x, y)` 四项逐字不变；锁定网络引脚集合不变；「被改动」「被删除」必须为空；新增至少一项。

**这条是硬规矩**：用户要求改动已锁定的部分时，先解释「改这个会动到已确认的结构」，取得明确同意后再写进 `unlockComponents` / `unlockNets`。不要为了让脚本通过而偷偷解锁。

## 闭环收敛

用户说「把报错修掉」「跑到 DRC 干净」时用收敛器，不要手工一条条试。

```bash
python scripts/converge.py --design design.json --report out/report.json
```

需求单里可用 `faults` 描述已知问题（例如故意保留的一段悬空线），收敛器会先建出带问题的图，再按策略库修：

```json
"faults": [ { "fromPin": "R1.1", "dx": 0, "dy": -40, "net": "FAULT_STUB" } ]
```

三层判定，缺一不可：

1. DRC 条目数 = 0（逐条数，**不用布尔返回值**——严格模式下 warning 也会让它变 false）
2. 网表引脚集合与需求单一致（防「给悬空线起了已有网络名」导致的静默并网）
3. 轮次 ≤ 上限且有改善（`--max-rounds`，默认 5；同策略连续 2 轮无改善即止损）

策略库在 `references/error-playbook.md`。**表里没有的规则一律停手报 no-strategy**，不要猜着修，也不要为了让判定通过去改需求单。

## 在已有图上原地改（点哪改哪）

用户说「47 脚这里的 GND 不对」「把 C4 挪开」这类**针对某一张已存在图纸的局部修改**时，走这条路。
**不要重新生成一个工程**，也不要用「另存一版更新」来糊过去。

先看现状（只读，同时给出每个器件的引脚坐标）：

```bash
python scripts/revise_inplace.py --name preston-xxx --list --render out/before.png
```

写一张修改单，然后原地改：

```bash
python scripts/revise_inplace.py --name preston-xxx --patch fix.json --render out/after.png
```

局部看不清楚就放大（坐标是原理图坐标）：

```bash
python scripts/revise_inplace.py --name preston-xxx --list --zoom 690,430,810,510 --zoom-out out/zoom.png
```

修改单只写**要改的那一处**，`ops` 支持 `move / shift / rotate / mirror / remove_component / add_component /
add_wire / remove_wire / move_label / move_flag / add_label / add_flag / remove_label / remove_flag`。
完整字段、判定口径、顺序陷阱见 `references/inplace-revision.md`。

四条判据（缺一即 FAIL）：每条 op 在**重开会话后**真的生效；关会话后 `.esch2` 的 md5 变了；
**未被点名的图元零改动**；**网表不变**（除非修改单写 `allowNetChange: true`）。

两条必须记住的坑：

1. **`save()` 会撒谎**——无头下可能返回 true 而没写盘。只认文件 md5 + 重开回读，不要看返回值。
2. **删线会带走挂在上面的网络标签**。改线长要写 `remove_wire → add_wire → add_label`。

## 在同一个工程里重画（不新建工程）

> **铁律：用户指哪就只改哪。**
> 用户说「这个电容标了两个 +3V3」「这根线太长」，就只能动那一处；
> **整页重画哪怕画得更好，也算越权**——他会以为我在改图，其实整张都变了。
> 整页重画必须由用户明确要求（「整板重来一遍」），且命令要带 `--full`，
> 不带 `--redraw` 的 `gen.py --into` 现在会**直接拒绝执行**。

上面那一节是**改属性**（挪一个器件、加一根线）。当用户说的是「这块画得不对，重新画一下」
（例如「去耦那一块重排」「C3 连到别的 VDD 脚」），改属性不够，要**重跑摆放和布线规则**——
但不能新建工程。走这条路：

```bash
# 只重画 C3 这一块，其余图元一个都不动
python scripts/reflow.py --design design.json --into preston-xxx --redraw C3

# 一次重画多个（一整个功能块）
python scripts/reflow.py --design design.json --into preston-xxx --redraw C3,R1

# 按矩形挑：框里的器件都重画
python scripts/reflow.py --design design.json --into preston-xxx --region 560,380,760,560

# 取得用户同意后在原工程整页重画
python scripts/gen.py --design design.json --into preston-xxx --full
```

`--into latest` 取最新的那个工程，`--into auto` 表示「仅复用同名工程，找不到即停止」——
日常改图和用例脚本都该用 `auto`，这样永远不会多出 `-2 / -3 / …` 一版。

**判据**（`reflow.py` 自己比对，任何一条不满足就是 FAIL）：

1. 工程目录数不变——没有偷偷新建；
2. 块外器件零改动——未点名位号的 `primitiveId`、坐标、旋转与改前逐字一致；
3. 块外导线/符号/标签零改动——凡不在「删掉清单」里的图元，身份键与坐标不变
   （被删导线上的网络名跟着线一起重建，属于那一块自己，豁免）；
4. 网络不乱——任一网络引脚集合的变化只允许发生在被点名的位号上。

改前改后各出一张同区域图（`before.png` / `after.png`），人不用开 EDA 就能判。

**这两条路的边界**：改属性走 `revise_inplace.py`（快、不重排）；重画走 `reflow.py`（重排、但只排这一块）。
两者都不新建工程。

**局部重画不做的事**（要知道，别漏）：块外那根「原来给这颗电容供 VDD 的引线」不会被清理，
因为它不属于被点名的器件；确实要清就把它一起写进 `--redraw`，或用修改单删线。

## 符号与标签的画法判据（必须遵守）

这三条是"看图就能判"的硬规则，不满足就是画错，不要用"我觉得更好看"覆盖。

**① 符号朝向 = 引线方向的反向**（电源符号与地符号的 0° 基准相反，最容易搞混）：

| 引线在该端的方向 | 电源符号（+3V3 等） | 地符号（GND） |
|---|---|---|
| 向上 | 180 | 180（本体朝上） |
| 向下 | 0 | 0 |
| 向右 | 270 | 90 |
| 向左 | 90 | 270 |

判据：符号必须**朝外**（远离导线）。朝芯片/朝导线内部就是反了。

**② 符号不与导线、红点、文字重叠**：

- 符号挂在**引线末端**，电容 T 接在**中途（45）**，两者至少隔 15；
- EDA 会给每根**命名导线**自动印网名（蓝字），它删不掉（删线重加还会挂回原名）。
  所以"蓝字压红字"只能靠关「视图 → 显示 → 网络名称」解决，**不要试图靠挪符号去躲它**——挪到最后就离引脚越来越远。

**③ 相邻脚不许放宽符号（电源符号同样适用）**：

同侧、沿边距离 < 30、垂距 < 30、且网络不同 → 一律改用**竖排文字标签**。
64 脚 LQFP 脚距只有 10，而符号本体跨约 80，任何旋转都躲不开。
> 现状说明：`build.js.tmpl` 里这条目前只对地符号生效（`forceLabel`），**电源符号还没走这条检查**，
> 手工放电源符号时必须自己先看邻脚。

## 改图的四步（顺序不能乱）

1. **先备份**：`cp P1.esch2 .tmp/keep_$(date +%H%M).esch2`——没有备份就没有回滚点；
2. **单点验证**：一次只改一处，出 `--zoom` 放大图看清；
3. **看图**：判定 PASS 只说明"落盘了、没动别处"，**不说明画得对**；
4. **改规则后先小范围跑**：先 `--redraw C3` 试跑，PASS 再扩到整块。

细节与复盘见 `references/inplace-revision.md` 第十节。

## 电源/地标注：短线 + 网络标签（2026-12-06 定稿画法）

64 脚这类密排芯片，**不要在每个电源脚上挂宽符号**（符号跨 80，脚距只有 10，任何朝向都压邻脚）。
定稿画法：

```
VDD 脚 ── 短线 ──► 末端「3V3」网络标签
VSS 脚 ── 短线 ──► 末端「GND」网络标签
电容舱（单独一列，不与芯片引脚连线）：每颗电容两端各接标签
```

四条硬规则，缺一即叠字：

1. **文字方向跟线走**：竖线用竖排（`rotation: 90`），横线用横排（`0`）；
2. **同侧相邻脚必须长短错位**：一对脚（如 `18/19`、`31/32`、`47/48`、`63/64`，间距 10）
   两根短线**不能等长**——`GND` 用 20、`3V3` 用 35，标签沿引线方向错开 15，否则两个竖排文字必然重叠；
3. **滤波电容单独成列**：不往芯片脚上挤，电容两端各接 `3V3` / `GND` 标签（靠网名合并，不用连线）；
4. **改图顺序：先加后删**。删线再加同位置的新线，EDA 会把重叠段吞掉、连带删掉邻近的线
   （实测一次丢了 4 根 GND 短线）；必须先 `add_wire` 成功、确认存在，再 `remove_wire` 删旧的。

### 这两件事不要再试（已实测否掉）

- **输入标签与端口**：`addNetFlag` 用于电源符号。`sch_PrimitiveComponent.createNetPort` 有 beta 接口，纳入自动化前须独立验证。详见 [API 参考](references/lceda-api.md)。
- **`lib_Symbol.create` 不要用于生产**：文档标注 beta preview，`Do not use this API in a production
  environment`，且要连带建 `lib_Device`、关联封装，跨 4~5 个不稳定接口，风险远大于收益。

## 只读查询：接管用户已开的 GUI 会话读网表

用户已经在嘉立创里打开工程、图页显示着，只想核对网表（不改图）时，用这条命令。
它**不新建会话、不写盘、不关闭用户窗口**：

```bash
python skill/scripts/query_net.py --project <工程名> --page P1 \
  --expect "GND=9,+3.3V=8,BOOT0=2"
```

判定项（任一不过即 FAIL、退出码 2）：桥接已连通、会话为 GUI 且存活、当前图页存在且等于
`--page`、图页已渲染为分页、网表非空、每个 `--expect` 的脚数吻合、图档 SHA-256 前后一致、
会话保持开启。

定位规则与两个硬事实：

- **user 会话的 `path` 恒为 `null`**，不能用路径筛选，只能用 `--session` 或标题前缀（`--project`）；
- 判定桥接只看 `doctor` 的 `value.connected`，进程数与窗口句柄都不可靠；
- 对用户开的窗口执行 `session close` / `session abort` 会直接销毁他的窗口，只读场景禁止调用。

（早期曾写「启动 EDA 必须由用户完成」——**这条已作废**。根因是启动方式错了，不是代理不能启动，
见下一节。）

网表格式：`sch_Netlist.getNetlist('JLCEDA')` 返回 JSON（`version 2.0.0`），
顶层只有 `version / projectId / components / designRule / ...`，**没有 `nets` 键**；
网络须从 `components[<cid>].pinInfoMap` 反推（`{脚号: {name, number, net, ...}}`，`net` 空串=未接）。

## 启动与接管 EDA（启动指令返回后仍可用）

**代理可以自己启动嘉立创 EDA**——前提是用 CLI 的 `open`，不是 `Start-Process`。

```bash
python skill/scripts/open_eda.py --project <工程名>           # 没有就启动，已有就沿用
python skill/scripts/open_eda.py --project <工程名> --check   # 只查验，不动任何东西
```

| 现状 | 动作 |
|---|---|
| `doctor.connected == false` | `open --path <eprj3>`（可见窗口）→ 返回 sessionId → 默认等 30 秒再查验 |
| 已连通、且有该工程的 alive 会话 | **只调 `activate` 提窗，不再 open** |
| 已连通、但没有该工程的会话 | `open --path`（工程本来没打开，新建会话是正常的） |

判据三条（全过才 PASS、退出 0）：**有可见窗口**（`MainWindowHandle != 0`）、
`doctor.value.connected == true`、`session list` 里该会话 `status == alive`。

2026-12-07 实测（EDA 完全退出后冷启动）：

| 场景 | 结果 |
|---|---|
| `open --path` 冷启动 | **10.1 秒**返回 sessionId，`headless:false`、`path` 有值、`origin:cli` |
| 返回后 +30 秒 / +2 分 / +3 分 20 秒 | 同一 PID 与句柄，`connected:true`，会话一直 `alive` |
| 已在跑时再 `open --path` | **新建第二个会话**（renderId 2）+ 第二个窗口，**不沿用** |
| `activate` | 把已有窗口提到前台，不新建会话 |
| `open` 是否写盘 | 否，图档 SHA-256 前后一致 |

四条硬规则：

1. **已在运行时绝不再 `open`**——会造出第二个会话指向同一工程，之后 `invoke` 分不清改的是哪一个；
   要沿用只调 `activate`。
2. **不要用 `Start-Process lceda-pro.exe` 启动**——那样拉起的窗口会随命令结束消失。
   正确入口是 `lceda-pro open`（CLI 自己持有窗口）。早前“必须用户手动启动”的结论是错的，
   根因在启动方式，不在权限。
3. **`session close` 只关会话、不关窗口**（窗口留下来继续可用）；要连窗口一起收掉用
   `session close --destroy`。清理重复会话必须用后者，否则屏幕上会多一个不受控窗口。
4. **PowerShell 抓不到本程序 stdout**（CLI 帮助里明写）：必须用管道 `| Out-String`，
   或像脚本一样走 subprocess 捕获；`$x = & lceda-pro ...` 会得到空值。

## 工程命名

生成的工程名统一为 `preston-<title>`，**一个板子对应一个工程，改就用 `--into` 改它**。

同名工程已存在时，`gen.py` 会**拒绝新建**并打印正确的改法——这是有意的：以前每到一轮就
`createProject`，`auto-2` 一路涨到 `auto-42`，用户打开的还是旧工程，于是「怎么一直看不到修改」。
**不要用 `--new` 去「迭代」**，`--new` 只用于确实要留下一版对照的场合。

## 需求单要点

- `lcsc` 必须是立创 C 编号。选型时优先选**基础库**（`JLCPCB Part Class` 为 `Basic Part`），SMT 无上料费。
- `x` / `y` 是器件锚点，不是外形中心。
- `pins` 用 `位号.引脚号` 表示，引脚号取自器件符号定义，**不是按左右顺序猜的**。不确定就先放一颗读 `getGeometry`，把引脚号抄进需求单。
- `net` 是网络名，**同一网络必须同名**；不同名的导线即使几何相连也不会合并。
- 同一网络可以由**多段导线**拼成，每段仍是两引脚，按网络名合并（案例 D 的 GND 就是 4 段拼的）。
- `via` 是导线折点数组，用来绕开中途的其他引脚。不给则自动走 L 形，可能从别的引脚上穿过造成短路：

```json
{ "pins": ["U1.3", "U1.1"], "net": "VBUS", "via": [[230, 190], [230, 210]] }
```

## 警告声明（allowWarnings）

DRC 的 `warn` 不等于错。真实电路一定会有警告（NC 脚悬空就是典型），所以判定口径是：

- **`type` 为 `error` / `fatalError` 的，必须为 0**
- **`warn` 的，必须显式声明，否则一律判失败**

```json
"allowWarnings": ["CHECKFLOATPIN:U1.4", "ATTRMATCHCODE:C1"],
"allowWarningsNote": {
  "CHECKFLOATPIN:U1.4": "ME6211 的 4 脚是 NC，按数据手册本就不接"
}
```

键的优先级：`规则码:位号.引脚号` → `规则码:位号` → `规则码:图元名` → `规则码:*` → 只写规则码。

**这一条不能通融**：用户没说可以接受的警告，不要为了让判定通过就加进 `allowWarnings`，先解释清楚这条警告是什么。

## 必须遵守的三条规则

1. **读网表或 DRC 前必须打开文档**：`openDocument` → `waitForDocumentReady(tabId)` → `waitForAllDocsConsistent()`。少任何一步，网表会静默返回空字符串（约 3 ms，不报错），容易被误判成「没有网络」。
2. **连线坐标必须精确到引脚端点**。接口不做吸附，导线从引脚上穿过不算连通。一律用 `getGeometry` 读实际坐标，不要按器件位置推算。
3. **相邻两点必须水平或垂直**。斜线会被拒绝（`WIRE_GEOMETRY_INVALID`）；两引脚不共线时拆成水平段 + 垂直段。

## PCB 阶段的两条规则

1. **坐标单位是 0.1 mm，不是 mm**。器件 `getState_X` 与板框折线都用这个单位。按毫米余量画板框会让板框只有实际的 1/10 大，焊盘全落在板外，布线一条都布不通（作业日志会写 `Pin ... is outside the board outline`）。毫米要 ×10 再传。
2. **不要手工挪器件，让板框去包住导入位置**。`pcb_PrimitiveComponent.modify` 改坐标后焊盘几何不跟着更新，DRC 会报「焊盘间距 0」。

布线用作业模型，不要用同步接口：

```js
const jobId = (await eda.pcb_Document.startAutoRouting()).jobId;  // 轮询 getAutoJobStatus
```

`autoRouting()` 返回的 `success:true` 只表示作业跑完，**布通数要看 `successNetsCount`**。

## 已知限制

- **原地改只改"位置类"图元**：移动/旋转/增删器件、增删导线、增删网标与标签都可以；改器件型号、改封装、改符号内部图形不支持（那要在 GUI 里做）。
- 只支持「器件 + 导线 + 网络名 + 网络标签 + 电源/地符号」，不支持层次图与总线。
- 走线是"直连 + 单拐点 + 通道绕行"三档候选，不保证像布线器一样优雅；PCB 侧自动布局不稳定，已弃用。
- 器件必须能在立创库按 C 编号查到，本地自定义器件不支持。
- 板框是围绕焊盘的矩形，不支持异形板框。
- **"好不好看"不在判定里**：判定只管是否落盘、是否动了别的图元、网表是否变化。版式是否清爽要人看渲染图。

超出这些范围的请求，直接告诉用户「当前版本不支持」，不要尝试绕过或假装成功。

## 排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 网表为空且无报错 | 没打开文档 | 补 `openDocument` + 两步等待 |
| DRC 布尔返回 false 但 error 为 0 | 严格模式把 warning 也算不通过 | 用详细模式按 `type` 过滤，只看 error / fatalError |
| 器件放上去但没连上 | 坐标未对齐引脚端点 | 用 `getGeometry` 重新取坐标 |
| `PRIMITIVE_NOT_FOUND` | 图元 id 错了或器件已删除 | 回读器件列表确认 id |
| 改完重开，改动没了 | `save()` 在无头下未真正落盘 | 认 md5 + 重开回读；仍失败就用 `revise_inplace.py` 的报告定位 |
| 区域查询返回 0 条但图里明明有东西 | 异步刷新未完成（静默空） | 重试读取，别当"工程是空的" |
| GND 符号朝错方向 | 旋转表写错（历史错三次） | 跑 `scripts/probe_rot.py` 出四张单角度图核对，`0=下 90=右 180=上 270=左` |
| 标签被"挪到别处" | 只给 `net` 时按最近匹配 | 用 `from` 或 `primitiveId` 指定，别让它猜 |
