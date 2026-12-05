# 2026-12-05 冷启动实测（模拟评委第一次拿到仓库）

## 怎么做的

不读自己的环境，直接当陌生人：

```bash
rm -rf /d/cold-test
git clone /d/lceda-wish /d/cold-test     # 只含已提交文件，与 GitHub 上一致
cd /d/cold-test
unset OPENAI_API_KEY OPENAI_BASE_URL OPENAI_MODEL   # 不出示任何密钥
```

克隆下来 46 个文件，与仓库 `git ls-files` 数量一致。然后**照 README 的原文一步步敲**。

## 结果

| 步骤 | README 写的 | 实测 |
|---|---|---|
| `python --version` | 3.9+ | ✅ 3.13.14 |
| `lceda-pro doctor` | 期望 connected:true | ⚠️ **找不到命令**（该机器 PATH 无 D:\lceda-pro） |
| `python skill/scripts/preflight.py` | 四项全 OK | ✅ 四项全 OK（自己能找到安装目录） |
| `bash demo/run-all.sh` | 5 个 PASS | ✅ **通过 5 / 失败 0** |
| 删掉所有 `out/` 再单独跑 A | PASS | ✅ PASS（目录自动创建，不报 FileNotFoundError） |
| `design_check.py bad-design.json` | 退出码非 0 | ✅ 退出码 1，报 7 处错误 |
| `run.sh --max-rounds 0` | FAIL | ✅ FAIL，指「DRC 未归零：1 条」 |

**无密钥、无本地配置、无缓存产物的情况下，五个案例全过。**

## 唯一发现的问题：README 第 2 步会失败

`lceda-pro doctor` 假设 CLI 在 PATH 里。评委机器上大概率不在（安装包不会自动加），
于是第一反应是「装的东西没用」——而实际上 `preflight.py` 自己会去常见安装目录找，四项全过。

**这是文档问题，不是功能问题。** 已改：把 `preflight.py` 提为第一项验证，`lceda-pro doctor`
降为「想单独验客户端时」的可选项，并给出完整路径写法。

## 还没覆盖的

- **异机未测**：这次是同一台机器、不同目录。真正的陌生机器上还可能有显卡/DPI/系统语言差异，
  以及客户端首次激活这一关没法在这里模拟。
- **首次激活流程**没走：本机客户端已激活，评委要自己拿激活码。
- 生成出来的工程会累积在客户端工程列表里（`preston-*`），评委跑完会看到几十个，属正常现象。

## 结论怎么用

这一条对应验收表 E-03。措辞要准：

> 通过（本机冷克隆：`git clone` 后无密钥跑 5/5；异机实测仍待做）

**不写「陌生环境已验证」**——同机不同目录不等于陌生环境。差的那一步是「换台电脑」，不是「换个文件夹」。
