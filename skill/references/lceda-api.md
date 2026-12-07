# 嘉立创 EDA 专业版 CLI API

以下接口签名和说明来自本机 4.1.126 的 `lceda-pro doc api`。版本更新时重新查询。

| 接口 | 签名与语义 |
|---|---|
| `SCH_SourcePrimitiveAttribute.addNetLabel` | `addNetLabel(options)`，接收页面标识、`net`、锚点 `x/y`，以及可选的 `rotation`（默认 0）和 `mirror`（默认 false）。本工程横排用 0、竖排用 90。 |
| `SCH_SourcePrimitiveWire.add` | `add(options)`，每次创建一条导线，保留折线顶点。文档要求端点重合；T 型分支须在主线上切段。junction 由有效连接渲染，文件无独立 junction 图元。指定 `net` 时首段中点附带网名显示属性。 |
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
