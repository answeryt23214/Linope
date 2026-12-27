# DeepSeek Harness 与 Linope 的三题实测

在这三道题上，DeepSeek Harness 原始输出通过 2 题，Linope 上次原始输出通过 1 题。差异来自第三题的补丁能否直接应用。给未能应用的补丁加上 `git apply --recount` 后，两组都通过了 3 题。这项复测不计入原始得分。

| 题目 | DeepSeek Harness 原始通过数 | Linope 原始通过数 | DSH 模型轮次 | DSH 工具调用 |
|---|---:|---:|---:|---:|
| 01 NodeBB 有序集合 | 277/278 | 277/278 | 3 | 7 |
| 02 NodeBB 上传目录 | 35/35 | 35/35 | 7 | 14 |
| 03 Ansible 迭代器 | 8/8 | 7/8 | 5 | 8 |
| 原始按题正确率 | **66.67%** | **33.33%** | 15 | 29 |

## 实验条件

- 使用 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) 的官方 npm 包 `@deepseek-ai/dsh@0.3.0-rc.4`，Node 24.22.3，headless 模式，提供方 `deepseek-official`，模型 `deepseek-flash`。
- 逐题核对题面、基准提交、模型名和官方评测镜像。每题独立会话，附加只读查阅和只返回 unified diff 的指示，实际调用了 read 和 grep。第二题有一次 grep 查找了不存在的 upload.js，随后模型找到了 uploads.js。
- 用原始回答去掉 Markdown 代码围栏后的补丁在全新容器中执行 [SWE-bench Pro V2 官方脚本](https://github.com/scaleapi/SWE-bench_Pro-os/tree/66f92766bba642462d4bbe5479e83f91f9211862/v2)。每题要求新增测试和回归测试全部通过。没有人工修改生成的代码。
- DSH 第一题在第 31 行出现补丁格式错误，导致新增的 min/max 测试返回 7，预期为 5。单独重算行数后通过 278/278。只运行三题各一次，不能推断完整数据集上的表现。

## 原始记录

| 题目 | 题面和回答 | 工具与模型事件 | 正式测试 | 行数复测 |
|---|---|---|---|---|
| 01 | [查看](predictions/01-NodeBB.json) | [日志](01-NodeBB-ye2kxa/events.jsonl) | [断言](../swe-score-qq9NqH/01/official/verifier.log) | [断言](../swe-score-qq9NqH/01/recount/verifier.log) |
| 02 | [查看](predictions/02-NodeBB.json) | [日志](02-NodeBB-cECZTG/events.jsonl) | [断言](../swe-score-qq9NqH/02/official/verifier.log) | 无需复测 |
| 03 | [查看](predictions/03-Ansible.json) | [日志](03-Ansible-IRL1qg/events.jsonl) | [断言](../swe-score-qq9NqH/03/official/verifier.log) | 无需复测 |

[DSH 评分明细](../swe-score-qq9NqH/summary.json) · [Linope 评分明细](../swe-score-YXteqk/summary.json) · [DSH 会话与用量核对](session-check.json) · [DSH 配置](headless.yml)

在 Linope 根目录运行以下命令即可复测已保存的 DSH 回答，不会调用模型。

```powershell
node benchmark/test/swe-bench-pro.ts --replay .linope/validation/dsh-swe/predictions 0 1 2 --recount
```
