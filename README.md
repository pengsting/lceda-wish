# lceda-wish · 许愿式硬件开发 Agent

> 从一句产品构想生成可编辑的嘉立创EDA专业版工程（`.eprj3`），并在后续需求变更时**在原工程上做精准增量改版**，闭环把 ERC/DRC 修到 0 报错。

参赛话题：`#立创EDA AI生态热身赛`

赛道：AI Agent（Agent Skill 形态）

---

## 这个项目解决什么问题

现有 AI 画板工具是「一次性」的：生成完即固化。用户提一句「加个电量检测」「主控换 3.3V」「板框加长 5mm」，只能整份重画——之前人工调好的布局、已确认的结构与工艺约束、已核对过的网表全部丢失。

硬件设计的本质是迭代，不是生成。本项目把「生成」升级为「可迭代、可收敛、可审计」的工程循环，并让「这次改版没改坏」这件事第一次可以被机器验证。

## 三项核心能力

1. **许愿式生成**：构想 → 设计契约（电源树 / 模块划分 / 器件选型含立创编号与库存 / 板框层叠工艺）→ 可编辑 `.eprj3` 工程 + 全套制造文件。
2. **约束锁定账本**：用户确认过的位号、网络拓扑、连接器位置、板框层叠、已布铜皮落成机器可读的锁，作为改版的唯一授权边界。
3. **闭环收敛**：ERC/DRC 结构化报错 → 分类（可自动修 / 需重选型 / 需人工决策）→ 修复 → 重跑，直到 0 错误；同策略连续无效即止损，不死循环、不假装通过。

## 为什么能「精准改版」

.eprj3` 是文件夹工程格式，源码为**纯文本 JSON 记录流**（一行一条记录，`type` 字段区分 DOCHEAD / COMPONENT / WIRE / ATTR 等），改版改动可以逐行审查。

但**验收判据不是行级 diff**。实测发现无头会话对已有工程的原地改动不落盘（`save()` 返回 true 而文件不变），跨会话重开时新增图元返回 `PRIMITIVE_NOT_FOUND`，详见 [`docs/research-notes/2026-12-05-persist.md`](docs/research-notes/2026-12-05-persist.md)。

因此改版判定改为**约束账本的语义比对**，比按行数统计更贴近「改没改坏」这件事：

| 判据 | 机器可判形式 |
|---|---|
| 锁定器件未动 | `(Unique ID, 立创编号, x, y)` 四项与账本逐字一致 |
| 锁定网络未动 | 引脚集合完全一致 |
| 没有删旧建新 | `Unique ID` 不变即身份连续（变了说明是重建，PCB 关联会断） |
| 只增不改 | 「被改动」「被删除」两个列表必须为空 |

**默认全锁**，改版需求单必须用 `revise.unlockComponents` / `revise.unlockNets` 显式声明放开哪一块，未声明一律不许动。越权时在生成开始前就 FAIL，不浪费一次生成成本。

## 当前状态

**阶段 2 进行中：生成链路 + 改版账本**（2026-12-05）

已验证：

| 能力 | 状态 |
|---|---|
| 需求单 → 原理图 + 网表 + DRC 0 错误 | 通（警告需显式声明） |
| 多器件多网络 + 导线绕点 | 通（案例 D：LDO + 双电容 + 指示灯，4 网络） |
| 主控级器件（64 脚 MCU）最小系统 | 通（案例 F：STM32F103RCT6，6 器件 3 网络，71 秒，PCB DRC 0） |
| 全自动画主控板：去耦电容 T 接在自己 VDD 引线上 + 正交布线 | 通（案例 G：4 颗电容各挂各脚，GND 9 脚 / +3V3 8 脚全对） |
| 在**已有工程**上原地改图（不新建、不重画） | 通（案例 H：三 op 修改 → md5 变化 → 重开仍生效 → 未点名区域零改动 → 网表不变） |
| 在同一个工程里**局部重画**（只排被点名的那一块） | 通（`reflow.py`：C3 / C3+R1 两次实测，块外器件/线/符号/标签零改动，工程数不变） |
| 整页重画但**工程不变**（`gen.py --into`） | 通（擦净 18 线/18 标签/5 符号/6 器件 → 重画数量一致） |
| 器件导入 PCB、画板框、自动布线、PCB DRC 归零 | 通（2/2、4/4 布通，0 条报错） |
| 导出 BOM / 坐标 / Gerber | 通 |
| 增量改版：账本锁定 + 语义比对 + 越权拦截 | 通 |
| DRC 闭环收敛：定位 → 修复 → 重跑 → 止损 | 通（原理图，实测 1 轮归零） |
| 需求单契约校验（毫秒级，错误定位到字段） | 通（案例 E） |
| 自然语言 → 需求单 | **通**（DeepSeek-V4.1-Flash，三条需求实测通过） |
| ERC 单列检查 | 未开始 |

进度与踩坑记录见 [`docs/research-notes/`](docs/research-notes/)。

## 目录结构

```
lceda-wish/
├── README.md              本文件
├── ACCEPTANCE.md          目标验收表（量化指标）
├── docs/
│   ├── api-notes.md       接口与坑速查（按模块）
│   ├── research-notes/    实测记录与踩坑
│   ├── design-contract.md 约束账本格式规范
│   └── convergence.md     收敛判据与止损规则
├── skill/
│   ├── SKILL.md           给 AI 的作业指导书
│   ├── references/
│   │   ├── error-playbook.md  规则码 → 修复动作
│   │   └── design-schema.md   需求单契约（自然语言入口的地基）
│   └── scripts/
│       ├── preflight.py   环境自检
│       ├── lceda_cli.py   CLI 封装
│       ├── design_check.py 需求单校验（不启动 EDA）
│       ├── nl2design.py   自然语言 → 需求单（可选模型适配层）
│       ├── gen.py         生成 + 网表断言 + 账本
│       ├── revise.py      改版编排 + 锁定校验
│       ├── converge.py    闭环收敛 + 止损
│       └── js/            在 EDA 内执行的脚本模板
├── cases/
│   ├── a-coldstart/       从零生成一路 LED 指示电路
│   ├── b-revise/          基线之上追加第二路，锁定部分零改动
│   ├── c-converge/        带悬空导线，收敛到 DRC 归零
│   ├── d-power/           5V 转 3.3V 电源板，多器件多网络绕线
│   ├── e-nl/              自然语言入口契约（不依赖模型即可判定）
│   └── f-mcu/             STM32F103RCT6 最小系统（主控级器件）
└── demo/                  演示脚本
```

## 环境要求

| 依赖 | 版本 | 说明 |
|---|---|---|
| 嘉立创EDA专业版客户端 | **4.1.94+**（实测 4.1.126） | 必须处于**打开状态**，半离线模式（查立创器件库需联网） |
| Python | **3.9+**（实测 3.12.10 / 3.13.14） | 只用标准库，无需 pip 安装任何包 |
| bash | Windows 下需 Git for Windows | 案例脚本是 `.sh`；Windows 用 Git Bash 执行 |

操作系统：Windows 10 19041+ / macOS / Linux。

### 安装步骤

1. **装客户端**：从 <https://lceda.cn/page/download> 下载嘉立创EDA专业版并安装。
2. **激活**：首次启动按提示完成激活（激活码在 <https://lceda.cn/page/desktop-client-activation>）。
3. **设运行模式**：半离线。
4. **装 Python**：从 <https://www.python.org/downloads/> 下载 3.9 以上版本，**安装时务必勾选 "Add python.exe to PATH"**。
5. **Windows 补 bash**：装 Git for Windows，并把 `C:\Program Files\Git\bin` 加进 PATH（或直接用 Git Bash 窗口）。

### 逐项验证

关掉终端重开，先跑一键自检：

```bash
python --version                     # 期望 Python 3.9 以上；报错说明 PATH 没配好
python skill/scripts/preflight.py    # 期望四项全 OK
```

`preflight.py` 会自己去找客户端安装目录，检查四件事：可执行文件、版本 ≥ 4.1.94、端点连通、版本一致。缺什么直接说缺什么。

> 想单独验客户端也可以：`lceda-pro doctor`，期望 `"connected":true`。
> **若提示找不到命令**（很常见，安装包不会自动加 PATH），改用完整路径
> `"D:\lceda-pro\lceda-pro.exe" doctor`，或者跳过——`preflight.py` 已经验过这一项了。

两项都过再往下跑案例，否则会遇到看不懂的报错。

> Windows 提示：`python` 若被「应用商店占位符」劫持（执行后无输出、退出码 9009），
> 说明 PATH 里那个是空壳。到「设置 → 应用 → 应用执行别名」里关掉 `python.exe` 与 `python3.exe`，
> 或把 Python 安装目录提到 PATH 前面。

### 运行命令

每个案例都是「固定输入 → 脚本执行 → 断言校验」，**不需要大模型 API Key** 即可复现。

```bash
# 一次跑完五个案例，最后打印汇总
bash demo/run-all.sh

# 也可以单独跑
cd cases/a-coldstart && bash run.sh   # 从零生成：原理图 + PCB + 制造文件
cd cases/b-revise   && bash run.sh   # 增量改版：锁定部分零改动
cd cases/c-converge && bash run.sh   # 闭环收敛：1 条报错 -> 0 条
cd cases/d-power    && bash run.sh   # 电源板：5 器件 4 网络，含绕线与警告声明
cd cases/e-nl       && bash run.sh   # 自然语言入口契约：合法放行、非法拦截
cd cases/f-mcu      && bash run.sh   # 64 脚 MCU 最小系统：主控级器件能否画

# 反向验证（三条底线，都必须是 FAIL）
cd cases/c-converge && bash run.sh --max-rounds 0   # 不做修复，不许报通过
cd cases/c-converge && bash run-safety.sh           # 动作必定失败，2 轮后必须止损
python skill/scripts/design_check.py cases/e-nl/bad-design.json   # 坏需求单必须被拒
```

每个案例的最后一行是 `=== 判定: PASS ===`（或 FAIL 加具体原因），退出码 0 / 1。

生成物落在各自的 `out/` 目录：`report.json`（完整结果）、`ledger.*.json`（约束账本）、
`artifacts/`（BOM / 坐标 / Gerber）。工程本体在客户端工程列表中，名称形如 `preston-led-indicator-<序号>`。

运行前需客户端**处于打开状态**（`lceda-pro doctor` 返回 `connected:true`）。

**Windows 用户**：上面命令里的 `bash` 来自 Git for Windows。若终端里敲 `bash` 提示不认识，
用完整路径代替即可：

```powershell
& "C:\Program Files\Git\bin\bash.exe" demo\run-all.sh
```

## 模型接入与兼容性

**核心链路不依赖模型。** 五个案例全部是确定性脚本，没有 API Key 也能跑通并给出 PASS/FAIL ——
评委在自己机器上 clone 下来即可复现，不会因为缺密钥而卡住。

**模型只出现在一个可选位置：把一句话翻译成需求单。**

```
一句话需求  →  nl2design.py（可选，任意 OpenAI 兼容接口）  →  design.json
                     ↓ 没有接口时：只输出提示词，交给任意 Agent 翻译
design.json →  design_check.py（契约校验，毫秒级）  →  gen.py  →  工程 + 制造文件
```

**其他用户需要充值吗？不需要。** 三种用法，按需选：

| 姿态 | 需要密钥/付费 | 谁做翻译 | 什么时候用 |
|---|---|---|---|
| **A（默认）用户的 Agent 自己翻译** | **不需要** | 用户正在用的那个 Agent（它本身就是模型） | 交互式使用，绝大多数情况 |
| B 脚本直连厂商接口 | 需要，按量计费 | 厂商模型 | 无人值守、批量生成 |
| C 人按契约手写需求单 | **不需要** | 人 | 调试、想亲手验契约 |

姿态 A 的完整流程，**零成本、零密钥**：

```
用户说一句话
   → Agent 跑 nl2design.py --print-prompt 取到提示词（含契约与样例）
   → Agent 按提示词直接输出 design.json
   → design_check.py 校验 → gen.py 生成
```

**所以评委 clone 下来，不配任何模型也能跑完五个案例，也能用自然语言入口。**
B 姿态只是给「不想经过 Agent、要一条命令跑完」的人准备的加速通道。

适配层用 OpenAI 兼容的 `/chat/completions`，厂商与模型通过参数切换，不绑定任何一家：

| 参数 | 环境变量 | 说明 |
|---|---|---|
| `--base-url` | `OPENAI_BASE_URL` | 默认 `https://api.openai.com/v1`；换厂商只改这一项 |
| `--model` | `OPENAI_MODEL` | 记录到运行结果，提交时注明模型名与版本 |
| `--api-key` | `OPENAI_API_KEY` | 没有则退化为「只生成提示词」模式 |

**实测状态（如实标注）**

| 层 | 状态 | 证据 |
|---|---|---|
| 需求单契约（限制模型的输出空间） | **已实测** | `cases/e-nl`：3 份合法需求单全放行，1 份故意写坏的报出 7 处具体错误 |
| 接口可达 + 密钥有效 + 模型名匹配 | **已实测**（DeepSeek） | `GET /v1/models` → HTTP 200，返回 `deepseek-flash`(DeepSeek-V4.1-Flash) 与 `deepseek-v4-pro`；见 `docs/research-notes/2026-12-05-model-probe.md` |
| 翻译调用 | **已实测通过**（DeepSeek-V4.1-Flash / `deepseek-flash`） | 三条自然语言需求全部翻译并通过契约校验；再经 `gen.py` 端到端生成两块板均 PASS（5 器件 4 网络布线 4/4、4 器件 4 网络 DRC 0） |

补一次可复现运行记录（两种方式任选）：

**方式一：本地配置文件（推荐，一次填好，之后跑案例自动读）**

```bash
copy demo\model.env.example demo\model.env
```

然后编辑 `demo/model.env`，填 `OPENAI_API_KEY=`。该文件已在 `.gitignore` 里；
已存在的环境变量优先，配置文件的不会覆盖它。

**方式二：临时环境变量**

```bash
set OPENAI_API_KEY=sk-xxx
set OPENAI_BASE_URL=https://api.deepseek.com/v1   # 换厂商只改这一行
set OPENAI_MODEL=deepseek-flash                   # 接口 id，不是界面显示名
cd cases/e-nl && bash run.sh
```

产物 `cases/e-nl/out/model-run.json` 会记录模型名、每条需求原文、翻译结果与校验结论。
已实测记录见 [`docs/research-notes/2026-12-05-model-probe.md`](docs/research-notes/2026-12-05-model-probe.md)。
余额不足时该文件记为 `outcome: "billing"` 并在终端标 `[SKIP]` —— **既不冒充通过，也不算作失败**，
充值后重跑同一命令会自动变成 `ok`。

**换模型不换契约。** 换厂商只需改 `--base-url` 与 `--model`；`design_check.py` 与 `gen.py`
不感知模型存在，因此不同模型的输出好坏可被同一把尺子比较。

## 已知局限

**能力边界**

- 只支持「器件 + 导线 + 网络名」。不支持电源符号、网络标签、层次图、总线、异形板框。
- 器件必须能按立创编号查到；本地自定义器件不支持。

**工程约束**

- **原地改版做不到**：无头会话对已有工程的改动不落盘（`save()` 返回 true 但文件不变，跨会话重开图元消失）。改版因此实现为「账本 + 重新生成 + 锁定校验」，产物是一个新工程，不是旧工程被改写。想要真正的原地改版，需要官方修复无头保存，或在 GUI 中打开并手工保存一次。
- 无头保存不可信这条会随版本变化，换客户端版本需重跑 `docs/research-notes/2026-12-05-persist.md` 里的验证。

**边界声明**

- CLI 当前不支持 SPICE 仿真与热电磁仿真，本项目不承诺电性能仿真结论，只承诺电气规则合规、网表一致性与可制造性。
- AI 生成的原理图仍需人工核对网表，本项目通过独立网表审计降低而非消除该风险。

## 许可

待定。
