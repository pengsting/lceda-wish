# 嘉立创EDA专业版 CLI 接口笔记

实测于 **4.1.126.e878aa07**。只记踩过的和验证过的，不抄文档。

## 一、调用方式

```
lceda-pro.exe open --headless [--path <eprj3>]     -> {sessionId}
lceda-pro.exe invoke --session <id> --code-file x.js [--timeout <ms>]
lceda-pro.exe session list / session close --session <id>
lceda-pro.exe doctor                               -> {endpoint, connected, versionMatch}
lceda-pro.exe doc api --class-name X [--method-name Y] [--search Z]
```

- **`--timeout` 默认只有 60 秒**，长任务必须显式传毫秒数，否则被砍。
- `invoke` 的返回值是 `{ok, value}`，`value` 常是被序列化成字符串的 JSON，要二次 `json.loads`。
- 一个 `lceda-pro.exe` 同时是 GUI 和 CLI。CLI 走本机 IPC，不需要联网（查立创器件库那步除外）。

## 二、会话与落盘（最容易踩的一块）

| 事实 | 证据 |
|---|---|
| 无头会话对**已有工程**的改动不落盘 | 关会话重开，新图元 `PRIMITIVE_NOT_FOUND`；文件 mtime/size 不变 |
| `sch_Document.save()` 返回 true 也可能是假保存 | 官方文档明写「headless 下可能返回 true 但未真正落盘」 |
| `pcb_Document.save()` 无头下直接返回 **false** | 实测 |
| `waitForPersistReady()` 通过**不等于**落盘成功 | 返回后文件仍未更新 |
| `getPersistState()` 必须传 `projectId` | 不传报 `PARAM_REQUIRED` |

**结论**：要做持久化交付，只能靠「`createProject` 建工程 → 同一流程内生成 → 关闭」，这条路径实测会落盘。
想改已有工程，当前版本做不到原地保存。

## 三、原理图（SCH）

### 身份与读取

| 接口 | 用途 | 坑 |
|---|---|---|
| `sch_SourcePrimitiveComponent.add` | 放器件 | 返回 `primitiveId`，是**一次性句柄**，不是身份 |
| `sch_SourcePrimitiveComponent.get` | 按 `designator` 或 `primitiveId` 读 | 两者同时传报 `PARAM_CONFLICT`；返回的 `properties["Unique ID"]` 才是身份键 `gge<N>` |
| `sch_SourcePin.getGeometry` | 取引脚端点坐标 | **连线前必须用它**，同一型号的不同器件引脚方位可能相反 |
| `sch_SourcePrimitiveComponent.replace` | 换型号但保身份 | 需要 `libraryUuid`，失败会整体回滚 |
| `sch_SourcePrimitiveWire.add` | 画导线 | 不做吸附；相邻点必须水平或垂直，否则 `WIRE_GEOMETRY_INVALID` |
| `sch_SourcePrimitiveWire.remove` | 删导线 | 定点删除，收敛器就靠它 |
| `dmt_Schematic.getAllSchematicPagesInfo` | 列图页 | 工程树异步刷新，一次读可能为空，要重试 |

### 网表与 DRC

- `sch_ManufactureData.getNetlistFile(name, 'Protel2')` 返回 `File`，要 `await file.text()`。
- `sch_Netlist.getNetlist` **已废弃**，返回空字符串，别用。
- **读网表和 DRC 前必须打开文档**：`openDocument(pageUuid)` → `waitForDocumentReady(tabId)` → `waitForAllDocsConsistent()`。
  少一步会**静默返回空**（约 3 ms，不报错），最容易被误判成「这块板没有网络」。
- `sch_Drc.check(strict, ?, detail)` 返回数组，每项 `{type, rule, primitives:[{primitiveId, name}]}`。
  `strict=true` 时 **warning 也会让布尔返回 false**，所以判定要逐条数、按 `type` 过滤，不要信布尔。

### 实测过的 DRC 规则码

| 规则 | 含义 | 处理 |
|---|---|---|
| `SHOWFLOATING` | 命名网络只有一个成员（悬空网） | 删该导线 |
| `SHOWDANDLING` | 未命名导线的自由端悬空 | 删该导线 |
| `Clearance Error` / `Board Outline to SMD Pad` | 间距类 | 需人决策 |
| `Connection Error` | 同网络未连通 | 需人决策或补线 |

**重要**：DRC 里的网络名（如 `$1N1`）与网表里的网络名（`LED_A`）是两套体系，匹配必须用 `primitiveId`。

## 四、工程与文档管理

| 接口 | 坑 |
|---|---|
| `dmt_Project.createProject(title, ...)` | 建完是**空工程**，不含任何文档 |
| `dmt_Project.openProject(uuid)` | 空白会话里 `getAllProjectsUuid()` 返回 0，拿不到 uuid；同会话 create + open 会造出两套同名 Board |
| `dmt_Board.getAllBoardsInfo` | 返回 `{name, schematic, pcb, parentProjectUuid}`，用 uuid 定位比按名字可靠 |
| `dmt_Board.createBoard` | 无参调用会连带建原理图 + PCB |
| `dmt_Schematic.createSchematic` | 不传 `boardName` 会建出**游离原理图**，后续按名选文档会选错对象 |
| `dmt_EditorControl.openDocument(uuid)` | 传图页 uuid；返回 `tabId`，后续等待都靠它 |

**工程结构脏的典型症状**：`原理图名称不唯一: Schematic1`——工程里有两套同名文档。
根因是同一会话里 `createProject` 与 `openProject` 各建一套。解法是两阶段：建工程 → 关会话 → `open --path` 新开会话。

## 五、PCB

### 坐标单位（本项目最大的坑）

| 数据来源 | 单位 |
|---|---|
| `pcb_PrimitiveComponent.getState_X/Y` | **0.1 mm** |
| 板框折线 `createPolyline` 的坐标 | **0.1 mm** |
| 布线作业日志里的 pin center | **µm** |

换算验证：器件 71.929 → 焊盘中心 7192.9 µm。按毫米画板框会让板框只有实际 1/10，焊盘全在板外。

### 接口

| 接口 | 用途 | 坑 |
|---|---|---|
| `pcb_Document.importChanges(undefined, true)` | 原理图导入 PCB | `true` 可跳过弹窗并等待 |
| `pcb_PrimitiveComponent.getAll` | 列 PCB 器件 | `getState_X/Y` 单位是 0.1mm |
| `pcb_PrimitiveComponent.modify(id, {x,y,rotation})` | 挪器件 | **挪了焊盘不跟着更新**，DRC 报「焊盘间距 0」，布线也废。别用 |
| `pcb_Document.autoLayout` | 自动布局 | 实测返回 `null`，器件不动，不稳定，已弃用 |
| `pcb_PrimitivePolyline.create('', 11, poly, 0.15, false)` | 画板框 | 层 11 = `BOARD_OUTLINE`；线格式 `[x1,y1,'L',x2,y1,x2,y2,x1,y2,x1,y1]`，**只写一个 `L`**，多写会画歪 |
| `pcb_Document.zoomToBoardOutline()` | 验证板框被识别 | 返回 true 只证明几何合法，**不证明尺寸对** |
| `pcb_Document.autoRouting()` | 同步布线 | `success:true` 只表示作业跑完，`successNetsCount` 可能为 0。**别用它判成败** |
| `pcb_Document.startAutoRouting()` | 作业模型布线 | 返回 `jobId`，配 `getAutoJobStatus` 轮询 + `getAutoJobLog` 看日志 |
| `pcb_Drc.check(true,false,true)` | PCB DRC | 与原理图 DRC 结构不同：`[{name, list:[{name, list:[{errorObjType, obj1, obj2, errData}]}]}]` |

**布线结果怎么判**：不要信引擎自报数字，从 PCB DRC 的 `Connection Error` 分组反推哪些网络没连通，更可信。

### 折线几何读取

`getState_Line` **不存在**。几何在 `getState_Polygon()`，返回 `{polygon: [...]}`。

## 六、文件导出

| 接口 | 返回 | 落盘方式 |
|---|---|---|
| `pcb_ManufactureData.getBomFile('bom')` | `File`（xlsx） | 客户端内转 base64 交回 Python 写盘 |
| `pcb_ManufactureData.getPickAndPlaceFile('pickplace')` | `File`（xlsx） | 同上 |
| `pcb_ManufactureData.getGerberFile('gerber')` | `File`（zip） | 同上 |
| `SYS_FileSystem.saveFile` | — | **会弹窗**，CLI 里用不了 |

## 七、器件库

- `lib_Device.getByLcscIds('C25804')` 按立创编号取器件，**需要联网**。
- 返回的 `properties["JLCPCB Part Class"]` 区分 `Basic Part` / 扩展库，前者 SMT 无上料费。
- 一次只能查一个编号，批量要循环。

## 八、写 JS 脚本时的语言层坑

- `ft.dx || 30`：`dx = 0` 会被当成假值吃掉。判断默认值要用 `=== undefined`。
- 顶层可以直接 `await` 和 `return`，返回值会被 CLI 序列化成 `value`。
- 没有像样的调试器，排查靠 `JSON.stringify` 分段返回。
- 定时器要用 `eda.sys_Timer.setTimeoutTimer`，不要用 `setTimeout`。
