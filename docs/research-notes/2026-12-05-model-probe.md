# 2026-12-05 模型接入实测记录（DeepSeek）

## 结论摘要

| 层次 | 结果 | 证据 |
|---|---|---|
| endpoint 可达 | **通过** | `GET https://api.deepseek.com/v1/models` → HTTP 200，0.26–0.80 s |
| 密钥有效 | **通过** | 同一次请求带 `Authorization: Bearer`，非 401/403 |
| 模型名匹配 | **通过** | 账号下 2 个模型，`deepseek-flash` 即 `DeepSeek-V4.1-Flash` |
| 翻译调用 | 首次 **402 余额不足**，充值后 **通过** | 见下节「充值后实测」 |

**代码侧不是失败原因。** 402 是账户余额为 0，请求已经完整到达厂商并被受理，只是无额度可用。

## 探到的模型

```
接口    : https://api.deepseek.com/v1   可达
可用模型: 2
  deepseek-flash           DeepSeek-V4.1-Flash   context 1048576
  deepseek-v4-pro          DeepSeek-V4-Pro       context 1048576
```

注意：`DeepSeek-V4.1-Flash` 是显示名，接口里要用 `deepseek-flash`。这正是加 `--probe`
的原因——模型名对不上时会报 404，看起来像「代码写错了」，其实是名字没映射。

## 402 的原始返回

```json
{"error":{"message":"Insufficient Balance (request_id: 98cb5bb1-0a97-4262-a020-61cd8a7388a1)",
          "type":"insufficient_balance_error",
          "code":"insufficient_balance_error"}}
```

脚本的处理方式：**退出码 2，原样打印厂商返回，并明确提示「402 是余额不足，不是代码问题」**。
`cases/e-nl` 会把这种情况记为 `[SKIP]`，既不算失败也不算通过——**不把「没做成」伪装成「做成了」**。

## 复现命令

```powershell
set OPENAI_API_KEY=sk-xxx
set OPENAI_BASE_URL=https://api.deepseek.com/v1
set OPENAI_MODEL=deepseek-flash

# 只验接口与模型清单，不消耗 token
python skill/scripts/nl2design.py --probe -o out/design.json

# 真的翻译三条需求并校验
cd cases/e-nl && bash run.sh
```

产物：

- `cases/e-nl/out/model-probe.json` —— 接口地址、可用模型清单
- `cases/e-nl/out/model-run.json` —— 模型名、每条需求原文、结论（`ok` / `billing` / `fail`）

## 充值后会自动变成什么

充值后重跑 `bash run.sh`，同一套代码会自动走完三条翻译，结论从 `billing` 变成 `ok`，
并把三条需求的结构（器件数、网络名）与预期比对。**不需要改任何代码**，因为这层判断
在做契约校验时就已经写好了。

## 充值后实测（15:57）

同一套代码、同一条命令，余额到账后结论从 `billing` 自动变成 `ok`，**未改任何代码**。

| 需求 | 结果 |
|---|---|
| `led`：3.3V 带一颗 0603 LED | 3 器件 / 3 网络（模型自己加了 100nF 去耦电容） |
| `ldo`：5V 转 3.3V，ME6211 + 输入输出电容 + 指示灯 | 5 器件 / 4 网络 |
| `dual`：在原 LED 板上再并一路 | 4 器件 / 4 网络 |

三条都通过契约校验：器件全接、无引脚跨网、每个网至少两脚。

**端到端再验一次**（模型需求单 → 真工程）：

```
设计 gen.py --design out/design.ldo.json
  器件 5 / 网络 4（VBUS、GND、+3V3、LED_A 引脚全对）
  原理图 DRC 0 error（2 条警告已声明）
  PCB 布线 4/4 / 板框 46.0 x 59.0 mm
  BOM 7124 / 坐标 7378 / Gerber 13080 字节
  判定 PASS

设计 gen.py --design out/design.dual.json
  器件 4 / 网络 4 / DRC 0 条 / 布线 4/4 / 判定 PASS
```

**所以「一句话 → 板子」这条链是真的通了**，不是只生成了一份好看的 JSON。

## 一个必须记下的教训：断言别查网络名

第一次跑 `led` 报 `[FAIL] 缺网络 LED_K`。查了模型输出——它把网络命名成 `LED_A / GND / +3V3`，
逻辑完全正确（R1.2–D1.1 是阳极侧，D1.2–C1.2 是地，R1.1–C1.1 是电源），还顺手加了去耦电容。

**是我的断言写错了**：契约允许模型自由给网络取名，用「必须叫 LED_K」去判，等于拿一个模型的口径
去卡另一个模型。

改成只查结构与连通性——器件数、网络数、每个器件都接上、每个网至少两脚、没有引脚跨网。
**判「能不能用」而不是判「像不像我写的」。**
