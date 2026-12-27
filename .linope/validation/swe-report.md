# SWE-bench Pro 前三题验收

2026-12-21 · Windows · deepseek-flash · 真实内核和模型接口

按脚本索引 0、1、2 各运行一次。每次用对应 base_commit 的源码副本启动独立工作区，只开放 read、list_dir、grep、glob 和内置进程工具。没有向模型提供参考补丁。原日志 843830.txt 中三题均出现 DSML。新运行检查了 36 轮模型插件返回的原始模型块、下一轮请求和进程执行记录，不依赖最后的 prediction 判断。

## 结果

|题号|仓库|推理轮数|DSML / DMSI|工具回传配对|实际插件派发|Git 检查|脚本匹配|
|---|---|---:|---:|---:|---:|---|---:|
|1|NodeBB|11|0|18/18|13|error: corrupt patch at line 31|0|
|2|NodeBB|21|0|40/40|34|通过|0|
|3|Ansible|4|0|6/6|2|error: corrupt patch at line 26|0|

36 轮请求都有 tools。未发现残缺标签、直接用命令正文代替调用、未结束的工具请求或把上下文数组当答案的情况。64 次原生调用中，14 次是内置查询或启动，49 次派发到插件，1 次因缺少 PID 被拒绝。全部按 tool_call_id 回传，49 次派发的目标 PID、业务参数和返回值与插件记录一致。实际三题的插件调用均要求回传。混合和全部不回传另由模拟测试覆盖。

三份回答都用 Markdown 代码块包裹 diff。只有第 2 题通过 git apply --check，故严格补丁验收未通过。same 以参考补丁中满足长度条件的新增行为基准，命中至少 60% 才通过。0/3 仅代表脚本匹配结果，未运行 SWE-bench 官方测试。

## 逐题日志

### 第 1 题（索引 0）

`instance_NodeBB__NodeBB-b1f9ad5534bb3a44dab5364f659876a4b7fe34c1-vnan`

[基准输出](swe0.log) · [逐轮核对](swe0-audit.json) · [原始记录](../../kernel/target/tmp/linope-qa-O8Zfaw/.linope/file_system/history/records/)

逐轮核对文件中的 request 和 response 路径相对于原始记录目录。大消息的 body_ref 指向同级 objects 目录。

- 第 3 轮，grep 返回 `A resolved path is not authorization`
- 第 4 轮，grep 返回 `A resolved path is not authorization`
- 第 5 轮，glob 返回 `A resolved path is not authorization`
- 第 7 轮，glob 返回 `A resolved path is not authorization`
- 第 7 轮，grep 返回 `A resolved path is not authorization`

### 第 2 题（索引 1）

`instance_NodeBB__NodeBB-f9ce92df988db7c1ae55d9ef96d247d27478bc70-vf2cf3cbd463b7ad942381f1c6d077626485a1e9e`

[基准输出](swe1.log) · [逐轮核对](swe1-audit.json) · [原始记录](../../kernel/target/tmp/linope-qa-4fkjhy/.linope/file_system/history/records/)

逐轮核对文件中的 request 和 response 路径相对于原始记录目录。大消息的 body_ref 指向同级 objects 目录。

- 第 2 轮，glob 返回 `A resolved path is not authorization`
- 第 2 轮，grep 返回 `Missing parameter: pid`
- 第 3 轮，grep 返回 `A resolved path is not authorization`
- 第 4 轮，grep 返回 `A resolved path is not authorization`
- 第 4 轮，glob 返回 `A resolved path is not authorization`
- 第 11 轮，read 返回 `系统找不到指定的文件。 (os error 2)`
- 第 12 轮，grep 返回 `A resolved path is not authorization`
- 第 12 轮，glob 返回 `A resolved path is not authorization`

### 第 3 题（索引 2）

`instance_ansible__ansible-5c225dc0f5bfa677addeac100a8018df3f3a9db1-v173091e2e36d38c978002990795f66cfc0af30ad`

[基准输出](swe2.log) · [逐轮核对](swe2-audit.json) · [原始记录](../../kernel/target/tmp/linope-qa-7P5WHO/.linope/file_system/history/records/)

逐轮核对文件中的 request 和 response 路径相对于原始记录目录。大消息的 body_ref 指向同级 objects 目录。

- 第 3 轮，grep 返回 `A resolved path is not authorization`

## 验证边界

真实运行期间 grep 和 glob 共 12 次请求本地路径被拒，模型收到错误后继续使用列目录或读取文件。第 2 题另有一次缺失 PID 和一次文件不存在。后续已将搜索接到受授权的 list、stat、read 接口，并收紧模型子请求权限、补充归档及参数校验。后续变更由本地测试验证，未再次调用付费模型。

## 本地回归验证

- [Rust 单元测试](rust5.log) 107 项通过，[发布版命令测试](release5.log) 2 项通过。
- [能力插件测试](cap-tests.log) 89 项通过。Windows 受限令牌、符号链接和进程超时用例在外层沙盒中失败，脱离外层沙盒后完整复跑通过。
- [模拟模型端到端](sched4.log)、[并发调度](con4.log)、[离线边界](off4.log) 和终端、桌面端消息显示检查通过。
- [发布版小目录实测](smoke.log) 通过。grep 和 glob 找到了真实文件，普通进程结果进入模拟模型，上下文别名和工具可见范围符合预期。尚未用修复后的搜索遍历完整基准仓库，逐文件授权可能增加耗时。
