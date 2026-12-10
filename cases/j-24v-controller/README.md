# 案例 J · 24V STM32 控制板

这是 24V STM32 整板原理图的可复现案例。以本地工程的库器件、PCB 坐标与 JLCEDA 网表为基线，按原厂典型电路重排降压区。输入范围、输出电流与连接器额定值是设计审查项目。

[查看高清整页原理图](schematic.png)

| 功能块 | 电路 |
| --- | --- |
| 电源输入 | J2 为标称 24 V 输入，配有保险丝、反接保护和 TVS。允许输入范围待确认。 |
| 电源转换 | `VIN_P` 和 `+5V` 跨区端口沿同一水平线排列，依次连接 XL4015E1 降压与 AMS1117-3.3 稳压。5 V 和 3.3 V 的设计负载待确认。 |
| 主控 | STM32F103RCT6、去耦、时钟、复位与启动配置 |
| 板外接口 | USB-C 与 CH340C 各画一区，两侧的 D+、D− 网标成对对齐。J2、J4 旁标示用途和脚序，J3、J5、J6 标示第 1 脚与主要复用功能。 |

J4 明确绑定基线使用的博穆 `2.54-1x6P直针` 库器件，采购编码为 `C37208`，封装为 `HDR-TH_6P-P2.54-V-M-1`。同一采购编码在 EDA 中也可能匹配到通用排针记录。

## 原厂资料查核

| 位号与订购料号 | 使用的资料和设计依据 |
| --- | --- |
| U1 · ST STM32F103RCT6，LQFP64 | DS5792 Rev 13，第 29 页图 7 与第 31 页起的引脚表核对 LQFP64 脚位。第 42 页图 12 用于检查供电与去耦。 [ST 引脚图](https://www.st.com/resource/en/datasheet/stm32f103rc.pdf#page=29) · [ST 供电图](https://www.st.com/resource/en/datasheet/stm32f103rc.pdf#page=42) |
| U2 · WCH CH340C，SOP-16 | CH340DS1 v3C 的引脚定义与 3.3V 工作条件。VCC（16）与 V3（4）都接 3.3V，USB D+／D− 接 5／6 脚。 [WCH 数据手册](https://datasheet.lcsc.com/datasheet/pdf/e2f14e51aaa60c793f1f0cbc8a5d5faa.pdf?productCode=C84681#page=3) |
| U3 · XLSEMI XL4015E1，TO263-5L | Rev 2.0，第 2 页查脚位，第 3 页图 4 查 5V 典型电路，第 4 页查封装。区内直连输入旁路、VC、SW、续流二极管、电感、输出电容及回授。C27 采用图 4 的 33 nF 前馈电容，跨接 5V 和 FB。沿用基线的 33 µH 电感、30 kΩ／10 kΩ 回授分压、二极管和滤波料号，负载、瞬态和稳定度待实测。 [XLSEMI 典型电路](https://www.xlsemi.com/datasheet/XL4015-EN.pdf#page=3) |
| U4 · HXY AMS1117-3.3，SOT-223 | 原厂资料第 1 页核对固定 3.3V 脚位，第 3、4 页检查稳压条件。原厂 3.3V 输出精度的测试条件从 5.3V 输入起算。本案使用 5V 电源轨，实际负载和温度范围内的稳压裕量须在制造前确认。 [HXY 数据手册](https://datasheet.lcsc.com/datasheet/pdf/3bb1ebbd1f6b9e1147b4693dd60ec9de.pdf?productCode=C5346136#page=3) |

## 生成与验收

从仓库根目录生成独立的原理图审查工程，并导出离线审查页。

```bash
python skill/scripts/gen.py --design cases/j-24v-controller/design.json --prefix preston-case-j-review --report cases/j-24v-controller/out/schematic-review/report.json --preview cases/j-24v-controller/out/schematic-review/schematic.png --schematic-only --brief
python skill/scripts/review_web.py --design cases/j-24v-controller/design.json --report cases/j-24v-controller/out/schematic-review/report.json --export-html cases/j-24v-controller/out/schematic-review/review.html
```

从仓库根目录运行：

```bash
bash cases/j-24v-controller/run.sh
```

生成独立的可编辑工程。横向 A2 原理图含十个有标题与用途说明的功能区。输入保护、降压、稳压、主控去耦、晶振、复位、启动、USB 与指示电路共使用 34 组原生导线直连。入口、出口、跨区讯号与共享电源保留网标。报告位于 `cases/j-24v-controller/out/report.json`，核对 56 个器件、67 个命名网络及 244 个已接脚位。PCB 使用约 100 × 80 mm 板框生成布局草稿。完整 PCB 布线、铺铜、制造检查、电源负载和温升仍需验收。

原理图验收记录保留三条有声明理由的 DRC 警告。制造审查须逐项复核器件属性、封装、端子及功率回路。
