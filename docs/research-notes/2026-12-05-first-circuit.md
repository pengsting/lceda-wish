# 2026-12-05 第一个完整电路：DRC 归零

目标：不复用零散测试，从空图页完整生成「电阻 + LED」电路，验证生成的原理图能否达到 **DRC 零报错**。

结论：**可以**。首次生成即 `drcCount = 0`，网表网络与引脚集合完全正确。

## 电路

| 位号 | 器件 | 立创编号 | 库类别 |
|---|---|---|---|
| R1 | 0603WAF1002T5E（10kΩ 0603 厚膜电阻） | C25804 | Basic Part |
| D1 | KT-0603R（0603 红色 LED） | C2286 | Basic Part |

两颗料都是**基础库**，SMT 无上料费——这是选型时的硬约束之一。

## 布局与引脚几何

器件水平放置，上下排列，引出线全部走竖直方向：

| 器件 | 锚点 | 引脚 | 连接点 | 所在边 |
|---|---|---|---|---|
| R1 | (300,200) | 1 | (280,200) | left |
| R1 | | 2 | (320,200) | right |
| D1 | (300,300) | 1 (A 阳极) | (320,300) | right |
| D1 | | 2 (K 阴极) | (280,300) | left |

**注意极性器件的引脚方位与电阻相反**：电阻 pin1 在左、pin2 在右；这颗 LED 的 pin1(A) 在右、pin2(K) 在左。按「pin1 总在左边」的惯性写代码，阴阳极会接反。

## 连线

两条竖线，四个端点全部落在引脚连接点上，无悬空：

| 导线 | 折线 | 网络名 |
|---|---|---|
| 1 | `[280,200 → 280,300]` | `LED_K` |
| 2 | `[320,200 → 320,300]` | `LED_A` |

## 网表验证

```
(
LED_A 
R1-2 0603WAF1002T5E-2 Input   
D1-1 KT-0603R-A Passive 
)
(
LED_K 
R1-1 0603WAF1002T5E-1 Input   
D1-2 KT-0603R-K Passive 
)
```

两个网络各含 2 个引脚，网络名与连线时指定的一致，引脚号与器件定义一致。

## DRC 验证

```json
{"drcCount":0,"drcByType":{},"drcSample":[]}
```

`sch_Drc.check(true, false, true)` 严格模式下返回空数组——**没有 error，也没有 warning**。

对比上一轮的 2 条 `SHOWDANDLING`：差别仅在于导线另一端是否接实。这反证了 DRC 判定是真实有效的，不是恒真。

## 三步等待缺一不可

本轮完整调用顺序：

```
add 器件 / add 导线  →  openDocument(pageUuid)  →  waitForDocumentReady(tabId)
                     →  waitForAllDocsConsistent()  →  getNetlistFile / sch_Drc.check
```

实测耗时：`waitForDocumentReady` 返回 `true`，`waitForAllDocsConsistent` 返回 `{ok:true,timeout:false}` 约 645 ms。

少任一步的后果：

| 缺哪步 | 后果 |
|---|---|
| 缺 `openDocument` | 网表 / DRC 静默返回空（3 ms，不报错） |
| 缺 `waitForDocumentReady` | 文档可能仍在加载，读到半成品 |
| 缺 `waitForAllDocsConsistent` | 画布未重建，读到上一版结果 |

## 尚未验证

- PCB 端：`importChanges` / `autoLayout` / `autoRouting` / 铺铜
- 电源与地符号（`addNetFlag`）的引脚偏移量
- BOM / Gerber / 坐标文件导出
- 增量改版（`replace` 保器件身份）与 `netlistComparison`
