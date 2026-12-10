# lceda-wish · 许愿式硬件开发 Agent

从产品构想生成可编辑的嘉立创 EDA 工程（`.eprj3`）。需求变化时，用器件、网表和图元差异核验原工程中的局部改版。

参赛话题 `#嘉立创EDA AI生态热身赛`

赛道为 AI Agent（Agent Skill）。

## 从需求到整板

1. **一次问齐缺项。** 按项目确认用途、输入电压范围与保护、输出及负载、主控和外设、端子、板框及交付范围。已有答案直接复用，改版只确认变化和授权范围。
2. **查核原厂数据手册后出图。** 用户指定或 Skill 推荐的每颗 IC 都要按完整料号和封装查核。依据原厂引脚表、工作条件及典型应用电路设计，记录资料来源和调整理由。
3. **生成、改版和验收。** 生成原理图与网表，按交付阶段推进 PCB。已确认的器件和网络由约束账本锁定。局部改图保留原工程，失败时按对应流程还原。DRC 闭环重查并在连续无效时停止。

**整板主案例**为 24 V STM32 控制板。新版原理图将电源端口沿同一水平线排列，成对对齐 USB D+、D− 网标，并在接头旁标出用途和关键脚位。重开工程核对了 56 个器件、67 个网络和 244 个已连接脚位。 PCB 布线、铺铜、最终 DRC 和实际负载测试仍待验收。 [案例 J 说明](cases/j-24v-controller/README.md) · [查看新版高清整页原理图](cases/j-24v-controller/schematic.png)

## 快速开始

1. 克隆 [仓库](https://github.com/pengsting/lceda-wish)，安装并激活[嘉立创 EDA 专业版](https://lceda.cn/page/download) 4.1.94+（实测 4.1.126），设置为半离线模式。准备 Python 3.9+ 和 Bash，Windows 可用 Git Bash。
2. 打开 EDA 后运行环境自检。写入用例开始前，保存工作并退出 EDA，由生成脚本打开独立会话。使用独立测试工程运行案例，同名工程冲突时按脚本提示处理。

```bash
python skill/scripts/preflight.py
python skill/scripts/selfcheck.py
bash cases/j-24v-controller/run.sh
```

Agent 的操作说明见 [SKILL.md](skill/SKILL.md)。它能启动 EDA、从已打开的 GUI 工作阶段唯读查询当前图页网表，并可附加原理图 DRC 明细。使用者 GUI 写入已验证单一标签的可逆操作；日常改版走独立 CLI 会话。

## 本機原理圖審查

```bash
python skill/scripts/review_web.py --design design.json --report out/report.json
```

開啟 [本機審查頁](http://127.0.0.1:8765/)，可放大區塊、搜尋元件、查網路及預覽位置微調。審查操作由本機程式完成，無需模型金鑰。

加上 `--project <工程.eprj3>` 可在報告對應的單頁工程微調網標，或沿同軸直線微調雙腳元件。兩端導線會伸縮，共用母線的接點與其他支路保持原位。先儲存並關閉該工程。套用時會備份圖頁，重開後核對分支端點、網標及網表。瀏覽器可切換修改前後的圖面。

## 案例与预期结果

从仓库根目录运行。各案例在 `out/` 输出相应报告或产物。

| 案例 | 命令 | 预期结果 |
| --- | --- | --- |
| A 新建 | `bash cases/a-coldstart/run.sh` | R1、D1 两器件、两网；生成 PCB 和制造文件。 |
| B 改版 | `bash cases/b-revise/run.sh` | 增加第二路 LED，锁定器件和网络保持一致。 |
| C 收敛 | `bash cases/c-converge/run.sh` | 修复悬空导线并复查；加 `--max-rounds 0` 时应失败。 |
| D 电源 | `bash cases/d-power/run.sh` | 5 器件、4 网，脚位和 PCB 布线符合需求单。 |
| E 契约 | `bash cases/e-nl/run.sh` | 合法需求单通过，坏需求单被拦截；可选模型翻译。 |
| F MCU | `bash cases/f-mcu/run.sh` | 6 器件、3 网，网表匹配 STM32 最小系统需求单。 |
| G 自动布局 | `bash cases/g-mcu-auto/run.sh` | 原理图 `+3.3V`、`GND`、`BOOT0` 分别有 8、9、2 个引脚。 |
| H 原地修改 | `bash cases/h-inplace/run.sh` | 只移动指定 LED 网标，重开后生效，网表保持一致。 |
| I 局部重画 | `bash cases/i-reflow/run.sh` | 只重画 R1 范围，块外图元与 PCB 文件保持一致。 |
| J 整板 | `bash cases/j-24v-controller/run.sh` | 56 器件、67 网，PCB 布局零越界与重叠。 |

## 模型接入

交互式 Agent 直接询问并整理需求；完整需求单可跳过访谈。脚本直连时，`nl2design.py` 识别 `needsInput`，集中列出待回答的问题并返回退出码 `3`，保留已有设计文件。

固定需求单案例可在没有模型密钥时运行。真实模型已验证 **DeepSeek-V4.1-Flash**（API ID `deepseek-flash`）。复制 [配置样例](demo/model.env.example) 为 `demo/model.env`，填入自己的密钥，再执行 `bash cases/e-nl/run.sh`。参见[模型实测记录](docs/research-notes/2026-12-05-model-probe.md)。需求追问接口已用模拟回复验证，真实对谈后重新选型的整板流程待端到端验收。

## 验收与演示

- [目标验收表](ACCEPTANCE.md) 与 [API 实测及限制](skill/references/lceda-api.md)
- [演示指令](demo/COMMANDS.md)；录制时展示实际输入、工程、验收报告，以及案例 C 的失败与修复流程。视频简介保留参赛话题。
- 原理图 DRC 与网表比对分别记录。独立 ERC 接口待确认，电源性能和量产条件另行验收。

许可待定。
