# 照抄就能跑的命令清单

用于录屏。**全部在终端里敲，不在 EDA 里敲。**

## 0. 开终端前的准备

- 关掉所有终端窗口重开一个（PATH 改动只对新窗口生效）
- 先确认三件事：

```bash
python --version
lceda-pro doctor
cd D:/lceda-wish && python skill/scripts/preflight.py
```

期望：Python 3.9+、`"connected":true`、自检四项全 `OK`。

## 1. 素材①：四个案例全量跑（约 8 分钟）

```bash
cd D:/lceda-wish
bash demo/run-all.sh
```

最后应该是：

```
============================================================
汇总
============================================================
  PASS  案例 A：从零生成一路 LED 指示电路
  PASS  案例 B：增量改版（锁定部分零改动）
  PASS  案例 C：DRC 闭环收敛
  PASS  案例 D：5V 转 3.3V 电源板（多器件多网络绕线）

通过 4 / 失败 0
```

镜头：停在终端，让四行 PASS 和“通过 4 / 失败 0”停留 2 秒再切。

## 2. 素材②：看 EDA 里的成品

```
C:\Users\<你的用户名>\Documents\LCEDA-Pro\projects\preston-5v-to-3v3-ldo-3
```

双击里面的 `.eprj3`，或在终端：

```bash
lceda-pro open --path "C:/Users/70525/Documents/LCEDA-Pro/projects/preston-5v-to-3v3-ldo-3/preston-5v-to-3v3-ldo-3.eprj3"
```

镜头顺序：原理图（5 个器件、4 条网络）→ 切 PCB 看走线 → 看板框尺寸。

## 3. 素材③：异常现场（最容易加分的一段）

先让它**故意不修**：

```bash
cd D:/lceda-wish/cases/c-converge
bash run.sh --max-rounds 0
```

期望结尾：

```
=== 判定: FAIL ===
  - DRC 未归零：1 条 {"warn": 1}
```

再让它**修复**：

```bash
bash run.sh
```

期望结尾：

```
=== 收敛过程 ===
  初始图: DRC 1 条  {"warn": 1}
  第 1 轮: DRC 0 条
      修复 SHOWFLOATING 悬空导线 -> 删除导线 xxxxxxxx

=== 判定: PASS ===
```

再让它**止损**（策略连续无效就停）：

```bash
bash run-safety.sh
```

期望结尾：

```
停止原因: 止损: SHOWFLOATING 连续 2 轮无改善
=== 判定: FAIL ===
```

三段连着拍，就是完整的“异常 → 定位 → 修复 → 修不好就承认”的闭环。

## 4. 素材④：改版账本

```bash
cd D:/lceda-wish/cases/b-revise
bash run.sh
```

终端末尾会是：

```
=== 改版变更清单 ===
  保持原样 : 2 个器件  (R1, D1)
  新增     : 2 个器件  (R2, D2)
  被改动   : 0 个器件  (无)
  网络未变 : LED_A, LED_K
  网络新增 : LED_A2, LED_K2
```

然后用编辑器打开账本文件给特写：

```
D:\lceda-wish\cases\b-revise\out\ledger.base.json
```

重点拍这几行：`"uniqueId": "gge1"`、`"x": 300`、`"y": 200` —— 这就是“锁住不许动”的东西。

## 5. 录完别删产物

`cases/*/out/` 里有 `report.json`、`ledger.*.json`、`artifacts/`（BOM、坐标、Gerber）。
成片里如果想展示“真的出了制造文件”，直接打开这些文件即可，不用重跑。
