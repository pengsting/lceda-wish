# 嘉立创 EDA 专业版 CLI API

## 用户指南与图面验收

绘制前阅读本次涉及的用户指南章节，操作按专业版当前行为执行。

| 操作 | 需要确认的行为与资料 |
| --- | --- |
| 放置、旋转和显示器件 | 旋转后属性位置可能自动调整。独立检查位号、名称及数值的显示位置。组内用对齐及网格控制排列。 [器件与属性](https://prodocs.lceda.cn/cn/schematic/place-device/index.html) · [对齐](https://prodocs.lceda.cn/cn/pcb/layout-align/index.html) |
| 导线、结点和网标 | 专业版网标是导线名称属性。以单一名称核对网表，区内检查 T 接与交叉点，给网标文字预留空间。 [导线／网络](https://prodocs.lceda.cn/cn/schematic/place-wire/index.html) · [网络标签](https://prodocs.lceda.cn/cn/schematic/place-net-label/) |
| 区框、说明与图页 | 图面说明采用独立文本。分页时核对图页与 PCB 所属板子，并按项目作用域验证跨页连接和跳转。 [文本](https://prodocs.lceda.cn/cn/schematic/place-text/index.html) · [图页](https://prodocs.lceda.cn/cn/schematic/file-new-schematic-page/) · [跨页连接标识](https://prodocs.lceda.cn/cn/schematic/place-off-page-connector/) |
| 设计规则和出图 | 检查电气规则、图纸范围与网格。用导出图逐区放大，检查位号、名称、引脚编号、网标、符号及边框有无遮挡。 [设计规则](https://prodocs.lceda.cn/cn/schematic/design-design-rule/index.html) · [图纸与网格检查](https://prodocs.lceda.cn/cn/schematic/design-check-drc/) · [导出 PDF／图片](https://prodocs.lceda.cn/cn/schematic/export-pdf-image/index.html) |

## 参考图面的读图要点

- TI 的降压评估板图把输入、转换器、电感、输出排成可用目光循线的一条主路径，输入旁路、续流、滤波和回授各自沿着短支路展开。初排时先放主路径，再放支路和可读的数值。 [TI TPS5430EVM-173 图 4-1](https://www.ti.com/lit/ug/slvu157a/slvu157a.pdf#page=15)
- ST 的 Nucleo 分开画电源、主控、除错和扩展接口。主控页将同轨去耦集中为并联一列，晶振及其负载电容作为独立小电路阅读。 [ST MB1136 C05 图页](https://www.st.com/resource/en/schematic_pack/mb1136-default-c05_schematic.pdf#page=3)
- SparkFun 将 USB-C、CC 电阻和 CH340C 放在同一区。D+、D− 是成对的短直线，UART 信号在接口处标记。稳压小区的输入与输出电容分别靠在相应一端。先核对实际库符号的引脚配置，再按此原则安排，必要时更换成已经校验过的等价符号。 [SparkFun Serial Basic 原理图](https://cdn.sparkfun.com/assets/learn_tutorials/8/3/7/Serial-Basic-CH340C_Datasheet.pdf)

## CLI 接口

以下接口签名和说明来自本机 4.1.126 的 `lceda-pro doc api`。版本更新时重新查询。

| 接口 | 签名与语义 |
|---|---|
| `SCH_SourcePrimitiveAttribute.addNetLabel` | `addNetLabel(options)`，接收页面标识、`net`、锚点 `x/y`，以及可选的 `rotation`（默认 0）和 `mirror`（默认 false）。本工程横排用 0、竖排用 90。 |
| `SCH_SourcePrimitiveWire.add` | `add(options)`，每次创建一条导线，保留折线顶点。文档要求端点重合；T 型分支须在主线上切段。junction 由有效连接渲染，文件无独立 junction 图元。指定 `net` 时首段中点附带网名显示属性。 |
| `SCH_PrimitiveWire.create` | 在活动图页写入区内正交导线，接上同组支线时编辑器切分主线并生成 T 型接点。案例 J 读回同一导线组 ID 和最终网表。 |
| `SCH_PrimitiveAttribute.modify` | 对已用 Source 放置的网标，用 `valueVisible: false` 隐藏局部网名。先保存已合并的导线组，再写入网标并等待同步。案例 J 中已比较保存后的显示属性和原始网表。 |
| `SCH_SourcePrimitiveComponent.addNetFlag` | `addNetFlag(options)`，类型枚举为 `Power`、`Ground`、`AnalogGround`、`ProtectGround`。0 度时 Power 朝上，三种地符号朝下。 |
| `SCH_PrimitiveComponent.createNetPort` | beta，`createNetPort(direction, net, x, y, rotation?, mirror?)`，方向为 `IN` / `OUT` / `BI`。已确认文档可查询，待验证实际放置。 |
| `SCH_SourcePrimitiveComponent.updateAttribute` | `updateAttribute(options)`，以页面标识、父图元 `primitiveId` 和属性 `key` 定位，可调 `x/y`、`rotation` 与显示状态。 |

Source 接口异步写入。用 `SCH_Document.waitForAllDocsConsistent` 等待画布同步，再读网表或 DRC；需要读取磁盘时，文档指定 `SCH_SourceDocument.waitForPersistReady`。

`session list` 回传会话 ID、来源、状态、路径和标题。本机已观察到 `origin=user` 的会话路径为空，也观察到路径为工程目录的情况。工程标题用于筛选候选；写入前必须唯一确认会话、工程及当前图页。检测到目标工程已有 GUI 会话时，生成器仍要求先保存并关闭目标工程，以便在工具会话关闭后执行文件层还原。

`format validate --file <P1.esch2>` 检查文件结构。现有工程实测为零错误，另有缺少 CANVAS 的警告和跨文件引用无法单独验证的提示。网表和视觉检查另行执行。

电容列实测：分段但未命名的版本生成 8 条自动网，另有 16 条悬空相关 DRC。每条母线采用单根折线、引脚坐标做顶点，并给母线和标签引线显式指定网名后，网表匹配 +3.3V/8、GND/9、BOOT0/2，画布渲染可见 T 接点。显式网名也会在母线旁产生文字。


## 手动 GUI 工作阶段的可逆局部修改

在 4.1.126 独立测试工程 `preston-selftest-20261207-led-indicator` 的 P1 实测。工作阶段为 `origin=user`、`headless=false`。验证范围为现有标签的 `updateNetLabel`、保存及同一工作阶段内的反向移动。

1. 用 `doctor` 确认桥接。按明确的会话 ID 取得存活的可见工作阶段，核对工程路径或目录。每次调用前用 `dmt_Schematic.getCurrentSchematicPageInfo()` 核对当前图页名称和 UUID。
2. 记录目标标签的 `primitiveId`、网名、坐标、旋转，以及图页快照、网表和文件 SHA-256。局部修改须保持工程和图页身份。
3. 在指定会话移动标签并保存。用同一会话重新读取标签坐标、其他图元和网表，再核对磁盘文件变化。测试中只移动了 `LED_A`，`LED_A` 和 `LED_K` 的脚位集合一致。
4. 失败试例先把标签从 (320, 270) 移至 (320, 275)，再对不存在的标签执行移动。确认第一笔已落盘而第二笔失败后，以原 `primitiveId` 在同一会话移回 (320, 270) 并保存。重新读取图页和网表，核对文件 SHA-256 与基线完全一致、会话仍为 alive。
5. GUI 会话保持开启。反向写入走编辑器接口；独立 CLI 工作阶段的备份覆盖还原流程需要在相应工作阶段关闭后使用。

此证据覆盖单一标签的成功写入及已知反向操作。任意批次自动回滚、并发编辑、超时后状态未知的处理仍待验收。普通批量修改继续走现有独立 CLI 流程。


## 原理图分区的原生图元

- `dmt_Schematic.modifySchematicPageTitleBlock(undefined, {Size: {showTitle: false, showValue: false, value: 'A2'}})` 在活动原理图页设置纸张尺寸。通过 `getSchematicPageInfo` 的 `Width` 和 `Height` 读回实际大小。
- `sch_PrimitiveRectangle.create` 的锚点是左上角，填充颜色传 `none`。该矩形不作为电气导线。
- 4.1.126 的旧 `sch_PrimitiveText.create` 直接写入时可能缺 `strikeout`，造成严格格式校验失败。先用 `sch_SourcePrimitiveText.add` 写入左下对齐的文字，再用 `sch_PrimitiveText.modify` 设置字号、粗体和颜色，可以保留完整格式字段与原锚点。
