# SWE-bench Pro 前三题工具耗时

Windows · deepseek-flash · 原版 benchmark/test/swe-bench-pro.ts · 独立工作区 · 真模型生成，Docker 官方验证

本轮只用内核归档里的计时。按请求 ID 将工具进程记录和调用方记录配对。插件往返取子请求 rtt_ms，含通信和结果返回。端到端取父请求 duration_ms，排队取父请求 wait_ms。端到端还包括派发前后的内核处理时间。计时无法单独分离插件内部 CPU 或磁盘时间。

每轮窗口从该轮第一条插件请求开始至最后一条结束，轮内并发只计一次。总窗口按轮次求和。进程查询、启动和 ping 等内核操作缺少相同的计时记录，仅统计次数。模型等待和 Docker 评分不计入插件窗口。失败或非零退出包含命令返回的非零退出码。

| 题目 | 官方结果 | 模型请求记录 | 模型发出的工具调用 | 有计时的插件请求 | 插件窗口合计 s | 最长插件窗口 s |
| --- | --- | --- | --- | --- | --- | --- |
| NodeBB 有序集合 | 未通过 | 13 | 37 | 31 | 46.04 | 8.21 |
| NodeBB 上传目录 | 未通过 | 16 | 31 | 25 | 31.82 | 4.74 |
| Ansible 迭代器 | 主动中止，未评分 | 12 | 16 | 11 | 22.26 | 6.60 |

第一、二题的最终回复没有可应用的统一差异补丁，官方测试均未通过。第三题在 PowerShell 读取了临时工作区的管理令牌后主动停止，未重跑。第三题第 12 次模型请求没有归档回复。三题的临时内核均已关闭。原版脚本在 finally 中继续请求已停止的内核关闭调度器，第三题的清理超时不计入工具耗时。表中仅包括实际完成且成对记录的插件请求。

## 前两题与第三题中止前的插件调用汇总

| 插件 | 次数 | 失败或非零退出 | 平均端到端 ms | 平均排队 ms | 平均往返 ms | 最长端到端 ms |
| --- | --- | --- | --- | --- | --- | --- |
| read | 28 | 0 | 2006 | 800 | 1004 | 4966 |
| pwsh | 15 | 6 | 2958 | 422 | 2223 | 8204 |
| grep | 14 | 0 | 2149 | 481 | 1426 | 4389 |
| str_replace_editor | 7 | 0 | 3285 | 1967 | 1177 | 7358 |
| edit | 2 | 0 | 842 | 0 | 472 | 892 |
| brave_free | 1 | 1 | 1454 | 0 | 1052 | 1454 |

## 1 · NodeBB 有序集合

内核操作 6 次。模型请求的插件操作 31 次，有完整计时 31 次。工具插件发出的 resource.operate 归档数为 0。

| 插件 | 次数 | 失败或非零退出 | 平均端到端 ms | 平均排队 ms | 平均往返 ms | 最长端到端 ms |
| --- | --- | --- | --- | --- | --- | --- |
| read | 15 | 0 | 2461 | 1162 | 1148 | 4966 |
| str_replace_editor | 7 | 0 | 3285 | 1967 | 1177 | 7358 |
| grep | 5 | 0 | 2139 | 537 | 1370 | 3743 |
| pwsh | 4 | 2 | 3708 | 0 | 3336 | 8204 |

### 各轮插件窗口

| 模型轮次 | 请求的工具 | 计时条数 | 窗口 ms |
| --- | --- | --- | --- |
| 1 | process_list | 0 | — |
| 2 | process_start, process_start, process_start, process_start, process_start | 0 | — |
| 3 | grep, pwsh | 2 | 2454 |
| 4 | read, read, read, read | 4 | 5337 |
| 5 | read, read, read, pwsh | 4 | 4944 |
| 6 | read, read, grep, grep | 4 | 4449 |
| 7 | grep, grep | 2 | 2674 |
| 8 | read | 1 | 845 |
| 9 | str_replace_editor, str_replace_editor, str_replace_editor | 3 | 3828 |
| 10 | str_replace_editor, str_replace_editor, str_replace_editor, str_replace_editor | 4 | 7924 |
| 11 | pwsh, read, read | 3 | 8205 |
| 12 | pwsh, read, read, read | 4 | 5376 |

### 逐次记录

| 轮次 | 工具 | PID | 目标或搜索条件 | 端到端 ms | 排队 ms | 插件往返 ms | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 3 | grep | 5 | . / sortedSetsCardSum (*.js) | 2453 | 0 | 2110 | ok |
| 3 | pwsh | 7 | List repository root files | 1758 | 0 | 1356 | ok |
| 4 | read | 4 | src/database/mongo/sorted.js | 887 | 0 | 518 | ok |
| 4 | read | 4 | src/database/postgres/sorted.js | 2050 | 898 | 1149 | ok |
| 4 | read | 4 | src/database/redis/sorted.js | 3513 | 2396 | 1112 | ok |
| 4 | read | 4 | test/database/sorted.js | 4966 | 3873 | 1090 | ok |
| 5 | read | 4 | src/topics/tags.js | 1087 | 0 | 736 | ok |
| 5 | read | 4 | src/controllers/accounts/posts.js | 2510 | 1099 | 1407 | ok |
| 5 | read | 4 | test/database/sorted.js | 4592 | 2849 | 1740 | ok |
| 5 | pwsh | 7 | Check git status and recent commits | 2168 | 0 | 1820 | exit 1 |
| 6 | read | 4 | src/controllers/accounts/helpers.js | 1061 | 0 | 713 | ok |
| 6 | read | 4 | src/controllers/accounts/posts.js | 3739 | 1560 | 2175 | ok |
| 6 | grep | 5 | src/controllers / getItemCount\|getItemData (*.js) | 1056 | 0 | 698 | ok |
| 6 | grep | 5 | src/database / sortedSetsCardSum (*.js) | 3743 | 1545 | 2195 | ok |
| 7 | grep | 5 | src / sortedSetCount (*.js) | 1220 | 0 | 767 | ok |
| 7 | grep | 5 | test/database/sorted.js / sortedSetTest1\|sortedSetTest2\|sortedSetTest3 (*.js) | 2222 | 1139 | 1079 | ok |
| 8 | read | 4 | src/controllers/admin/dashboard.js | 845 | 0 | 475 | ok |
| 9 | str_replace_editor | 6 | src/database/mongo/sorted.js | 857 | 0 | 471 | ok |
| 9 | str_replace_editor | 6 | src/database/postgres/sorted.js | 1978 | 868 | 1107 | ok |
| 9 | str_replace_editor | 6 | src/database/redis/sorted.js | 3440 | 2341 | 1095 | ok |
| 10 | str_replace_editor | 6 | src/controllers/accounts/helpers.js | 1220 | 0 | 651 | ok |
| 10 | str_replace_editor | 6 | src/controllers/accounts/helpers.js | 2944 | 1309 | 1629 | ok |
| 10 | str_replace_editor | 6 | src/controllers/accounts/posts.js | 5195 | 3493 | 1696 | ok |
| 10 | str_replace_editor | 6 | src/controllers/accounts/posts.js | 7358 | 5758 | 1593 | ok |
| 11 | pwsh | 7 | Syntax check and lint modified files | 8204 | 0 | 7834 | exit 1 |
| 11 | read | 4 | src/database/redis/sorted.js | 1204 | 0 | 817 | ok |
| 11 | read | 4 | src/database/postgres/sorted.js | 2696 | 1255 | 1437 | ok |
| 12 | pwsh | 7 | Run local eslint if installed | 2701 | 0 | 2332 | ok |
| 12 | read | 4 | src/database/mongo/sorted.js | 807 | 0 | 416 | ok |
| 12 | read | 4 | src/controllers/accounts/helpers.js | 2337 | 796 | 1537 | ok |
| 12 | read | 4 | src/controllers/accounts/posts.js | 4617 | 2711 | 1902 | ok |

## 2 · NodeBB 上传目录

内核操作 6 次。模型请求的插件操作 25 次，有完整计时 25 次。工具插件发出的 resource.operate 归档数为 0。

| 插件 | 次数 | 失败或非零退出 | 平均端到端 ms | 平均排队 ms | 平均往返 ms | 最长端到端 ms |
| --- | --- | --- | --- | --- | --- | --- |
| read | 11 | 0 | 1580 | 452 | 893 | 3445 |
| grep | 9 | 0 | 2155 | 450 | 1457 | 4389 |
| pwsh | 3 | 1 | 1861 | 0 | 1478 | 2307 |
| edit | 2 | 0 | 842 | 0 | 472 | 892 |

### 各轮插件窗口

| 模型轮次 | 请求的工具 | 计时条数 | 窗口 ms |
| --- | --- | --- | --- |
| 1 | process_list | 0 | — |
| 2 | process_start, process_start, process_start, process_start, process_start | 0 | — |
| 3 | pwsh, grep | 2 | 4744 |
| 4 | read, read | 2 | 2402 |
| 5 | read, read | 2 | 2318 |
| 6 | read, grep, grep | 3 | 3615 |
| 7 | grep, grep | 2 | 2725 |
| 8 | read, read, read | 3 | 3799 |
| 9 | read, grep | 2 | 1432 |
| 10 | edit | 1 | 892 |
| 11 | edit | 1 | 792 |
| 12 | read, grep, pwsh | 3 | 2440 |
| 13 | pwsh | 1 | 1580 |
| 14 | read | 1 | 1686 |
| 15 | grep, grep | 2 | 3396 |

### 逐次记录

| 轮次 | 工具 | PID | 目标或搜索条件 | 端到端 ms | 排队 ms | 插件往返 ms | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 3 | pwsh | 8 | Show current directory and contents | 2307 | 0 | 1946 | ok |
| 3 | grep | 4 | . / invalid-path | 4389 | 0 | 4015 | ok |
| 4 | read | 5 | src/controllers/admin/uploads.js | 861 | 0 | 489 | ok |
| 4 | read | 5 | test/uploads.js | 2032 | 904 | 1125 | ok |
| 5 | read | 5 | test/uploads.js | 862 | 0 | 527 | ok |
| 5 | read | 5 | src/file.js | 1985 | 891 | 1090 | ok |
| 6 | read | 5 | src/user/uploads.js | 1076 | 0 | 719 | ok |
| 6 | grep | 4 | src/controllers/uploads.js / saveFileToLocal\|invalid-path\|upload_path | 1072 | 0 | 719 | ok |
| 6 | grep | 4 | src/controllers/admin / createFolder\|uploadFile | 2908 | 1109 | 1794 | ok |
| 7 | grep | 4 | src / createFolder\|Folder exists\|/upload/file | 1175 | 0 | 798 | ok |
| 7 | grep | 4 | src/routes / upload | 2347 | 1188 | 1154 | ok |
| 8 | read | 5 | src/controllers/write/files.js | 815 | 0 | 462 | ok |
| 8 | read | 5 | src/api/files.js | 1968 | 838 | 1126 | ok |
| 8 | read | 5 | src/routes/write/files.js | 3445 | 2334 | 1108 | ok |
| 9 | read | 5 | src/middleware/assert.js | 1059 | 0 | 708 | ok |
| 9 | grep | 4 | src/controllers/admin/uploads.js / fs\.\|file\.exists\|nconf\.get\('upload_path'\) | 1081 | 0 | 734 | ok |
| 10 | edit | 6 | src/controllers/admin/uploads.js | 892 | 0 | 520 | ok |
| 11 | edit | 6 | src/controllers/admin/uploads.js | 792 | 0 | 424 | ok |
| 12 | read | 5 | src/controllers/admin/uploads.js | 1590 | 0 | 1219 | ok |
| 12 | grep | 4 | .eslintrc / caughtErrors\|argsIgnorePattern (*.js) | 1669 | 0 | 1290 | ok |
| 12 | pwsh | 8 | Syntax check modified file | 1697 | 0 | 1285 | ok |
| 13 | pwsh | 8 | Check git status and last commit | 1580 | 0 | 1203 | exit 1 |
| 14 | read | 5 | .eslintrc | 1685 | 0 | 1249 | ok |
| 15 | grep | 4 | public/src/admin / upload/file\|folder: | 1742 | 0 | 1353 | ok |
| 15 | grep | 4 | src/controllers/admin/uploads.js / params\.folder | 3009 | 1751 | 1252 | ok |

## 3 · Ansible 迭代器

内核操作 5 次。模型请求的插件操作 11 次，有完整计时 11 次。工具插件发出的 resource.operate 归档数为 1。

| 插件 | 次数 | 失败或非零退出 | 平均端到端 ms | 平均排队 ms | 平均往返 ms | 最长端到端 ms |
| --- | --- | --- | --- | --- | --- | --- |
| pwsh | 8 | 3 | 2994 | 792 | 1945 | 6218 |
| read | 2 | 0 | 944 | 0 | 532 | 970 |
| brave_free | 1 | 1 | 1454 | 0 | 1052 | 1454 |

### 各轮插件窗口

| 模型轮次 | 请求的工具 | 计时条数 | 窗口 ms |
| --- | --- | --- | --- |
| 1 | process_list | 0 | — |
| 2 | process_start, process_start | 0 | — |
| 3 | pwsh, pwsh | 2 | 3674 |
| 4 | pwsh | 1 | 2314 |
| 5 | pwsh, pwsh | 2 | 6596 |
| 6 | read | 1 | 917 |
| 7 | read | 1 | 970 |
| 8 | pwsh, pwsh | 2 | 4641 |
| 9 | pwsh, process_start | 1 | 1690 |
| 10 | process_start | 0 | — |
| 11 | brave_free | 1 | 1455 |

### 逐次记录

| 轮次 | 工具 | PID | 目标或搜索条件 | 端到端 ms | 排队 ms | 插件往返 ms | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 3 | pwsh | 4 | Locate repo and inspect git status | 1857 | 0 | 1459 | exit 1 |
| 3 | pwsh | 4 | List root directories to find repo | 3279 | 1848 | 1426 | ok |
| 4 | pwsh | 4 | List workspace contents and check target file | 2313 | 0 | 1863 | ok |
| 5 | pwsh | 4 | Find host state usages in play_iterator.py | 1958 | 0 | 1574 | ok |
| 5 | pwsh | 4 | Find all _host_states references in lib | 6218 | 2002 | 4209 | ok |
| 6 | read | 5 | lib\ansible\executor\play_iterator.py | 917 | 0 | 504 | ok |
| 7 | read | 5 | lib\ansible\executor\play_iterator.py | 970 | 0 | 560 | ok |
| 8 | pwsh | 4 | Search tests and changelogs for new method names | 2410 | 0 | 1995 | ok |
| 8 | pwsh | 4 | Inspect linope metadata directory | 4229 | 2483 | 1741 | exit 1 |
| 9 | pwsh | 4 | Check installed ansible version and path | 1690 | 0 | 1295 | exit 1 |
| 11 | brave_free | 7 |  | 1454 | 0 | 1052 | error |

## 主要观察

第一题第 10 轮，PID 6 的 4 次编辑请求分别排队 0、1309、3493、5758 ms。末次请求总计 7358 ms，插件往返 1593 ms。第一题第 4 轮，PID 4 的第 4 次读取耗时 4966 ms，其中排队 3873 ms。

第一题从根目录搜索 sortedSetsCardSum，限制为 *.js，端到端 2453 ms，插件往返 2110 ms。第二题从根目录搜索 invalid-path，端到端 4389 ms，插件往返 4015 ms。三题没有可计时的 glob 调用。Windows 原版脚本与此前 Linux 回放的系统、参数和调用序列不同，不能据此直接计算重构提速倍数。

## 如何核对

按 `index/catalog.json` 的请求记录关联子请求 caller.request_id 与父请求 request_id。单项计时按内核整毫秒记录，轮次区间按时间戳计算。内核处理、文件邮箱和结果提交开销可能计入往返时间，不能从这些数据单独计算纯文件 I/O。

[逐次计时 CSV](tool-timing.csv) · [原版脚本的评分记录](summary.json)
