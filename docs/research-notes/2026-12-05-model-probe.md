# 2026-12-05 模型接入实测记录（DeepSeek）

## 结论摘要

| 层次 | 结果 | 证据 |
|---|---|---|
| endpoint 可达 | **通过** | `GET https://api.deepseek.com/v1/models` → HTTP 200，0.26–0.80 s |
| 密钥有效 | **通过** | 同一次请求带 `Authorization: Bearer`，非 401/403 |
| 模型名匹配 | **通过** | 账号下 2 个模型，`deepseek-flash` 即 `DeepSeek-V4.1-Flash` |
| 翻译调用 | **未完成** | `POST /v1/chat/completions` → **HTTP 402 Insufficient Balance** |

**代码侧不是失败原因。** 402 是账户余额为 0，请求已经完整到达厂商并被受理，只是无额度可用。
所以「接口能不能接上」这一层已经实测过了，「翻译质量」这一层还没实地验证。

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
