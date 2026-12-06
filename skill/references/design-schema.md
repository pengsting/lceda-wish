# 需求单（design.json）契约

这不是「提示词建议」，是**机器判定的接口**。任何模型或人手写的需求单，都必须过
`skill/scripts/design_check.py`，否则 `gen.py` 在毫秒级直接拒绝，不会启动 EDA。

## 为什么要有这一层

自然语言入口里，翻译那一步由模型完成。模型会编出不存在的引脚（`R9.1`）、重复的位号、
把 `10k` 当立创编号、给坐标填中文。这些错误如果留到生成阶段才炸，代价是：

- 白等两三分钟（建工程 → 放器件 → 布线 → 导网表）
- 磁盘上留下一个半成品工程，还要手工清理
- 最坏的情况是**不报错但结果错了**（比如引脚号猜偏，DRC 不报，网表已经错）

所以：**先把契约立住，再让模型进来**。校验器的错误信息是写给模型看的——结构化、指到字段——
可以直接回灌给模型让它自己改，这也是 `nl2design.py` 重试一次的做法。

## 字段

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| `title` | ✅ | string | 工程名。`gen.py` 会加 `preston-` 前缀；建议英文短横线，中文会生成中文目录名 |
| `description` | 建议 | string | 一句话说明，进报告用 |
| `components` | ✅ | array | 至少一个器件 |
| `components[].designator` | ✅ | string | 位号 `U1`/`R1`/`C1`/`D1`，**不得重复** |
| `components[].lcsc` | ✅ | string | 立创编号，必须匹配 `^C\d+$` |
| `components[].x` `y` | 建议 | number | 器件锚点坐标，缺省按 `y = 200 + i*100` 自动排开 |
| `wires` | ✅ | array | 至少一段，否则是孤立器件 |
| `wires[].pins` | ✅ | [string,string] | `位号.引脚号`，两个元素，位号必须在 components 里 |
| `wires[].net` | ✅ | string | 同名即同网。电源用 `VBUS` / `+3V3` / `GND` |
| `wires[].via` | 可选 | [[x,y],…] | 折点。**两引脚之间夹着别的引脚时必须给**，否则导线穿脚短路 |
| `board.marginX/Y` | 可选 | number | 板框相对器件的余量，mm，默认 15 |
| `allowWarnings` | 可选 | [string] | `规则码:位号.引脚号`，如 `CHECKFLOATPIN:U1.4` |
| `allowWarningsNote` | 条件必填 | object | 给了 `allowWarnings` 就必须逐条给中文理由 |

`faults` 是收敛案例（`cases/c-converge`）专用字段，出现在 design 里会被忽略并提示。

## 校验器会拦下的常见错误

| 错误 | 校验器报什么 |
|---|---|
| 位号重复 | `components[1] 位号 R1 与 components[0] 重复` |
| 把参数当编号 | `lcsc「10k」不是立创编号：应为 C 加数字` |
| 引脚指向不存在的器件 | `wires[0] 引用了不存在的位号「R9」：已定义 ['R1']` |
| 一段导线塞三个引脚 | `wires[1] 的 pins 必须是正好两个元素的数组` |
| 折点写错 | `wires[2] 的 via[1] 必须是 [x, y] 两个数字` |
| 同引脚跨两个网络 | `引脚 R1.1 同时出现在网络「A」和「B」` |
| 放行警告不给理由 | `以下警告没有写理由（allowWarningsNote 里缺键）` |

只提醒不拦截的：中文标题、器件没给坐标、器件完全没连接、板框余量异常、同一引脚被多段导线
并入同一网络（多段拼网时正常）。

## 一图流

```
一句话需求
   ↓  nl2design.py（模型）或人写
design.json
   ↓  design_check.py      ← 毫秒级，错误可回灌给模型
   ↓  gen.py → build.js → EDA
原理图 / 网表 / DRC / PCB / 制造文件
```

## 用

```bash
# 单独校验
python skill/scripts/design_check.py cases/d-power/design.json

# 只生成提示词，交给任意 Agent 翻译（不需要密钥）
python skill/scripts/nl2design.py --prompt "画一块 5V 转 3.3V 的板子" --print-prompt

# 配了 OpenAI 兼容接口时直接翻译
set OPENAI_API_KEY=sk-xxx
python skill/scripts/nl2design.py --prompt "画一块 5V 转 3.3V 的板子" -o design.json
```

## 布局与画法开关（2026-12-05 新增）

| 字段 | 默认 | 作用 | 判据 |
|---|---|---|---|
| `autoPlace` | false | 打开后，**两端都接电源/地网的 2 脚器件**（去耦电容）会被摆到自己那颗电源脚外侧 `LEAD=40` 处，电源脚朝内 | `capWiring` 有记录；`layoutViolations` 为空 |
| `powerFlags` | false | 电源/地改用网络符号（引脚先出一段短线，符号挂线端） | 符号数与网表网络名 |
| `powerStyle` | `flag` | `flag` = 逐脚挂符号；`label` = 短线 + 网络标签（实测标签多了更乱，默认不开） | 符号/标签计数 |
| `keepPowerSpan` | 60 | 电源网跨度超过它就换成符号；**电容到自己电源脚的那段永远保留导线** | 导线数 |
| `skipPcb` | false | 只迭代原理图时跳过 PCB/工艺文件判定 | 判定里不含 PCB 项 |

### 画法硬规则（不是"能不能连通"，而是"像不像人画的"）

1. 符号本体必须**朝外**，方向按坐标算：本图 **+y 朝上**，`[0,+1]→0°`、`[+1,0]→90°`、`[0,-1]→180°`、`[-1,0]→270°`
2. **GND 符号朝向按实测表查**：`dir 左→0°、上→90°、右→180°、下→270°`（文档写的"0° 朝下"与实测不符）
3. **VDD 用竖排 `3V3` 网络标签、GND 用接地符号**（参考 WHEELTEC F103RCT6 主控图），电源符号的图形在渲染里几乎不可辨，容易与地混淆
3. 上下边引脚挂去耦电容时，电容横向让开 50 单位，给相邻地脚的地符号留位置
4. 电容朝向**不按库的旋转约定猜**：四个角度全试（循环里不能带 `&& !best`），硬判据"本体竖 ⇔ 两脚 x 相同"
5. 导线只连电容的**近端引脚**，不得穿过电容本体
6. 引脚与符号之间、引脚与电容之间优先用导线；同一网络只在必要处放一个符号

越界即判 FAIL 的两条自动检查（`out.layoutViolations`）：

- 线段伸进任何器件本体内部
- 符号朝向与所连导线共线（等于把符号盖在线上）
