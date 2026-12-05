# 2026-12-05 · PCB 自动布线打通：根因是坐标单位

## 结论

PCB 自动布线从「0 条布通」变成 **100% 布通、PCB DRC 归零**。根因不是布线引擎不行，是**板框画错了尺寸**。

```
案例 A（2 器件 2 网络）: 布线 2/2, PCB DRC 0, 板框 30×38 mm
案例 B（4 器件 4 网络）: 布线 4/4, PCB DRC 0, 板框 30×54 mm
```

## 定位过程

### 1. 同步 `autoRouting` 会说谎

`pcb_Document.autoRouting()` 返回 `{success:true, totalNetsCount:2, successNetsCount:0}`——
`success:true` 只代表「作业跑完了」，不代表「布通了」。必须看 `successNetsCount`。

正确做法是作业模型：

```js
const jobId = (await eda.pcb_Document.startAutoRouting()).jobId;
// 轮询 getAutoJobStatus，直到 state 为 completed / failed
const log = await eda.pcb_Document.getAutoJobLog(jobId);
```

### 2. 作业日志直接点破原因

```
[warning]: Pin R1.e7 (id 2, center=(10159.000000, -31074.000000)) is outside the board outline...
```

焊盘 **在板框外面**。

### 3. 换算出一套单位

| 量 | 值 | 推断单位 |
|---|---|---|
| 器件 `getState_X` / `Y` | 71.929 / -310.743 | **0.1 mm** |
| 作业日志 pin center | 10159 / -31074 | **µm（0.001mm）** |
| 我传进 `createPolyline` 的板框 | 56.929 … 86.929 | 被当成 **0.1 mm** |

验算：焊盘中心 (10159-4227)/2 + 4227 折合 7.1929mm，×10 = 71.929，与器件坐标完全吻合；
焊盘在 y=−31074µm = −31.074mm，×10 = −310.74，也吻合。

**结论：PCB 源数据坐标单位是 0.1mm，我按 mm 画板框，板框只有实际的 1/10 大。**
那块「30×111mm」的板，真实尺寸是 **3×11mm**，焊盘自然全在板外。

### 4. 修正

```js
var UNIT = 10;
var mx = marginMm * UNIT;   // 毫米余量 ×10 后才与器件坐标同单位
```

板框立刻变成 30×38mm，布线 100%。

## 附带查清的几件事

- **`zoomToBoardOutline()` 是板框是否被识别的判据**：返回 true 说明板框几何被接受。之前它返回 true，我误以为板框没问题——它只证明几何合法，不证明尺寸对。
- **手工 `modify` 器件坐标会让布线失败**：挪完之后，器件位置变了但焊盘几何没跟着更新，DRC 报「焊盘间距 0」。
  正确做法是：**不改导入位置，让板框去包住它们**。
- **`getState_Line` 不存在**：折线几何在 `getState_Polygon()`，返回 `{polygon:[...]}`，
  内部格式 `[x1,y1,'L',x2,y1,x2,y2,x1,y2,x1,y1]`（起点 + 一个 `L` + 后续坐标对）。
- **`pcb_Document.save()` 在无头下返回 false**，与原理图侧的落盘问题一致。

## 现在的判定

`gen.py` 里 PCB 这三项已从「提示」改回**硬性要求**，任一不满足即 FAIL：

1. `importChanges` 成功（器件导入）
2. `zoomToBoardOutline()` 为 true（板框被识别）
3. 布线 `successNetsCount == totalNetsCount` 且 PCB DRC 条目数 = 0
