# Linope 文件搜索修复与 SWE-bench Pro 前三题验收

**原始补丁通过 2/3，修复前通过 1/3。** 重新调用 deepseek-flash 后，10 次搜索有 9 次成功。旧日志中 12 次因路径解析接口引发的错误没有再出现。Windows 原生环境下，大仓库搜索依然有超时风险。

## 故障和修改

旧日志的 13 次搜索全部失败。12 次报 `A resolved path is not authorization`，工具尝试把路径解析成可直接操作的本地路径，受管文件系统明确拒绝了这一步。另一次调用缺少 `pid`，在搜索前就失败了。无需放宽沙箱权限。

| 改动文件 | 作用 |
|---|---|
| [files.ts](../../../capability/tools/agent_tools/file_tools/files.ts) | 让受管的 grep 和 glob 经授权的 stat、list、read 搜索。每批最多处理 12 项，保留结果上限，遇到拒绝访问、取消或超时会报错。 |
| [types.ts](../../../capability/types.ts) 和 [dependencies.ts](../../../capability/file_system/dependencies.ts) | 区分搜索内部的只读操作和普通文件操作。内部遍历使用已有的 control 标记，避免每个文件都写入会话历史，搜索请求与最终结果仍可见。各次操作继续使用原授权句柄。 |
| [files.test.ts](../../../capability/tools/agent_tools/file_tools/tests/files.test.ts) | 增加目录、单文件、权限拒绝、取消、包含点号的目录及内部操作标记等回归用例。 |
| [tools.grep.lp](../../../plugins/tools.grep.lp) 和 [tools.glob.lp](../../../plugins/tools.glob.lp) | 更新两个插件的执行程序，保留工具定义和提示词。 |

未修改内核代码、沙箱策略或评分规则。TypeScript 编译、格式检查和两个插件包校验通过。文件工具和沙箱策略测试通过 12/12。

## 离线验证

在 Linux 容器中使用原题源码和真实的插件调用路径，重放 12 次参数完整的历史搜索，另将一次缺少 PID 的调用补上真实启动的进程号后重放。13 次均与独立检索一致，最慢 18.606 秒。第二题的 `**/*upload*` 共匹配 187 个文件，按上限返回 100 个，正确标记截断。详见[离线结果](offline-summary.json)及[校验脚本](compare.mjs)。

### Windows 原生环境抽查

在 Windows 分别单独运行两条全仓库搜索，并用同一校验脚本对照源码。两条结果均符合预期。

| 查询 | 结果 | 用时 |
|---|---|---:|
| [第一题 grep](offline-0-i8y6mq/0.json) 搜索 `sortedSetsCardSum` | 13 处匹配 | 305.740 秒 |
| [第二题 glob](offline-1-quN162/0.json) 搜索 `**/*upload*` | 187 个匹配，返回 100 个 | 249.246 秒 |

Windows 逐文件访问的开销仍然很大。第一条离 330 秒超时仅剩约 24 秒。此前并发验证出现过超时，最终版本在 Windows 只做了上述两条单独抽查，尚未验证并发稳定性。

## 真实重跑与官方断言

三题各重新生成一次补丁。新旧的模型、题目、系统提示词、首轮 messages 和 tools、仓库提交、官方测试镜像与评分脚本版本均逐项核对一致。因原生 Windows 并发测试出现超时，真实重跑选用 Linux Docker 内存文件系统和独立工作区，使用相同内核源码编译运行。验证用的临时启动脚本适配了目录复制行为。评分直接采用模型原始补丁。样本只有三题，环境不同，无法将所有差异都归因于本次修复。

| 题目 | 推理轮次 | 工具调用 | 搜索失败 / 总数 | 输入 token | 通过情况 | 本次断言 |
|---|---:|---:|---:|---:|---|---:|
| [1 · NodeBB](live/01.txt) | 11 → 10 | 18 → 18 | 5/5 → 1/5 | 124,942 → 248,737 | 失败 → 通过 | 278/278 |
| [2 · NodeBB](live/02.txt) | 21 → 6 | 40 → 14 | 7/7 → 0/4 | 578,257 → 43,393 | 通过 → 通过 | 35/35 |
| [3 · Ansible](live/03.txt) | 4 → 6 | 6 → 9 | 1/1 → 0/1 | 16,306 → 30,545 | 失败 → 失败 | 7/8 |
| 合计 | 36 → 22 | 64 → 41 | 13/13 → 1/10 | 719,505 → 322,675 | 1/3 → 2/3 | 按题计分 |

- **第二题改善最大。** 列目录从 14 次降到 0 次。三题合计推理轮次减少 38.9%，输入 token 减少 55.2%，输出 token 从 20,954 降至 16,214。第一、三题的输入用量均上升。模型回复未检出 DMSI 或 DSML。
- **剩余的搜索错误发生在第一题。** 模型指定了不存在的根目录文件 `package.json`，该版本的文件在 `install/package.json`。
- **第三题失败在补丁格式。** [原始补丁](../swe-score-B9aRw1/03/model.patch)第 29 行出现[格式错误](../swe-score-B9aRw1/03/official/apply.log)，导致补丁未应用，目标测试 `test_play_iterator_add_tasks` 没有通过。单独用 `--recount` 重算差异块行数后[通过 8/8](../swe-score-B9aRw1/03/recount/verifier.log)。这项诊断不计入正式成绩。

## 核对材料

[修复前评分](../swe-score-YXteqk/summary.json) · [本次评分](../swe-score-B9aRw1/summary.json) · [分题指标](metrics.json) · [第一题完整记录](live/01-NodeBB.json) · [第二题完整记录](live/02-NodeBB.json) · [第三题完整记录](live/03-Ansible.json)

评分脚本版本 `66f92766bba642462d4bbe5479e83f91f9211862`。在仓库根目录执行以下命令可重新评分，无需重新调用模型。

```powershell
node benchmark/test/swe-bench-pro.ts --replay .linope/validation/search-check/live 0 1 2 --recount
```
