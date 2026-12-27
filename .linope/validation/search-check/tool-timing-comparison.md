# SWE-bench Pro 三题工具调用耗时

2026-12-21 晚间运行，模型均为 `deepseek-flash`。以下时间单位均为毫秒。**Linope 的逐项时间来自一次断网回放，DeepSeek Harness（DSH）的逐项时间来自原始会话。**

|题目|Linope 原始整题|DSH 原始整题|Linope 工具回放|DSH 工具实测|Linope 含搜索轮次回放|DSH 含搜索轮次实测|
|---|---:|---:|---:|---:|---:|---:|
|NodeBB 有序集合|67015|32676|22262|1832|21124|1777|
|NodeBB 上传目录|64142|31511|42594|4569|41791|4384|
|Ansible 迭代器|43090|24432|27231|4485|26659|4432|

## 计时方式

- 原始整题均不含评分。Linope 从调用 ask 到返回，DSH 从启动 CLI 到退出。DSH 三题各自从 turn/start 到 turn/end 为 15105、22385、19829 毫秒，整题时长还包含会话外的等待。
- [Linope 导出程序](linux/app/live.mjs)只保存整题耗时和各轮调用、结果。回放使用当时的 Linux 内核、插件与基准源码，三题并发，每题逐轮、轮内并发。通过内核命令接口提交，按原 PID 对应的插件重新映射，移除模型回传参数。未调用模型，不含模型等待及原始上下文处理。调度器启动另耗 170、172、178 毫秒，未计入下表。所有 read 内容与搜索返回数、错误状态均已核对。
- DSH 使用各题目录 home/sessions 下的 session.v4.jsonl.zstd，按 callId 匹配 tool/call 和 tool/result。单项记录包含等待结果发布的时间，同轮可能批量返回，无法分离纯执行时间。工作区路径缩写为相对路径。
- 轮内耗时从第一项发出到最后一项返回，每轮只计一次。含搜索轮次包括同轮并发的其他工具。参数、系统环境和计时方式不同，不能把回放数据从原始时间直接扣除以估计模型耗时。

## NodeBB 有序集合

[Linope 原始记录](live/01-NodeBB.json) · [DSH 工具事件](../dsh-swe/01-NodeBB-ye2kxa/events.jsonl) · [DSH 原始计时](../dsh-swe/predictions/01-NodeBB.json)

### Linope 离线回放 · 18 次调用

|轮次|工具|主要参数|调用耗时|本轮工具耗时|备注|
|---:|---|---|---:|---:|---|
|1|process_list|—|47|47||
|2|process_start|`capability=tools.read`|171|213||
|2|process_start|`capability=tools.grep`|213|||
|2|process_start|`capability=tools.glob`|213|||
|3|grep|`path=. pattern=sortedSetsCardSum`|20233|20233|返回 13|
|3|read|`file_path=src/database/mongo/sorted.js`|215|||
|3|read|`file_path=src/database/postgres/sorted.js`|346|||
|3|read|`file_path=src/database/redis/sorted.js`|508|||
|4|read|`file_path=test/database/sorted.js limit=100 offset=560`|176|630||
|4|read|`file_path=types/database/zset.d.ts limit=60 offset=190`|279|||
|4|read|`file_path=src/topics/tags.js limit=55 offset=185`|382|||
|4|read|`file_path=src/controllers/accounts/posts.js limit=55 offset=225`|495|||
|4|read|`file_path=src/controllers/accounts/helpers.js limit=45 offset=170`|630|||
|5|grep|`path=test/database/sorted.js pattern=sortedSetTest1\|sortedSetTest2`|166|166|返回 45|
|6|read|`file_path=types/database/zset.d.ts limit=195 offset=1`|248|248||
|7|grep|`path=types/database/index.d.ts pattern=type NumberTowards\|type RedisStyle`|155|155|返回 5|
|8|glob|`path=src/database pattern=**/sorted.js`|425|425|返回 3|
|9|grep|`path=package.json pattern="redis"\|ioredis`|145|145|No such file or directory (os error 2)|

### DSH 原始会话 · 7 次调用

|轮次|工具|主要参数|调用耗时|本轮工具耗时|备注|
|---:|---|---|---:|---:|---|
|1|grep|`pattern=sortedSetsCardSum`|1752|1777||
|1|read|`file_path=src/database/mongo/sorted.js`|1756|||
|1|read|`file_path=src/database/postgres/sorted.js`|1763|||
|1|read|`file_path=src/database/redis/sorted.js`|1769|||
|2|read|`file_path=test/database/sorted.js offset=575 limit=70`|48|55||
|2|read|`file_path=src/topics/tags.js offset=195 limit=40`|52|||
|2|read|`file_path=types/database/zset.d.ts offset=220 limit=20`|53|||

## NodeBB 上传目录

[Linope 原始记录](live/02-NodeBB.json) · [DSH 工具事件](../dsh-swe/02-NodeBB-cECZTG/events.jsonl) · [DSH 原始计时](../dsh-swe/predictions/02-NodeBB.json)

### Linope 离线回放 · 14 次调用

|轮次|工具|主要参数|调用耗时|本轮工具耗时|备注|
|---:|---|---|---:|---:|---|
|1|process_list|—|50|50||
|2|process_start|`capability=tools.grep`|217|238||
|2|process_start|`capability=tools.read`|237|||
|2|process_start|`capability=tools.glob`|238|||
|3|grep|`include=*.js pattern=invalid-path`|21425|24059|返回 16|
|3|glob|`pattern=src/controllers/admin/uploads.js`|21374||返回 1|
|3|grep|`include=*.js pattern=uploadFile\|uploadFiles\|folder`|24059||返回 100|
|4|read|`file_path=src/controllers/admin/uploads.js`|174|515||
|4|read|`file_path=src/file.js limit=140`|277|||
|4|read|`file_path=test/uploads.js limit=80 offset=360`|380|||
|4|read|`file_path=src/middleware/assert.js limit=50 offset=80`|515|||
|5|read|`file_path=src/routes/admin.js limit=40 offset=75`|308|17732||
|5|read|`file_path=test/uploads.js limit=75 offset=1`|474|||
|5|grep|`include=*.js pattern=saveFileToLocal\(`|17732||返回 12|

### DSH 原始会话 · 14 次调用

|轮次|工具|主要参数|调用耗时|本轮工具耗时|备注|
|---:|---|---|---:|---:|---|
|1|grep|`pattern=invalid-path path=.`|1836|1839||
|1|grep|`pattern=upload path=src\controllers\admin\upload.js`|1836||路径错误|
|2|read|`file_path=src\controllers\admin\uploads.js`|58|67||
|2|read|`file_path=src\file.js limit=80`|62|||
|2|read|`file_path=src\user\uploads.js limit=80`|64|||
|3|read|`file_path=test\uploads.js offset=100 limit=80`|45|48||
|3|read|`file_path=test\uploads.js offset=360 limit=80`|45|||
|3|read|`file_path=src\file.js offset=78 limit=85`|45|||
|4|grep|`pattern=createFolder\|uploadFile\|upload_file\|upload/file\|folder path=src include=*.js`|2302|2307||
|4|grep|`pattern=upload_path\|saveFileToLocal path=src include=*.js`|2303|||
|5|read|`file_path=src\middleware\assert.js offset=75 limit=70`|70|70||
|6|read|`file_path=src\controllers\uploads.js offset=140 limit=80`|47|238||
|6|read|`file_path=src\image.js offset=150 limit=50`|62|||
|6|grep|`pattern=should fail to upload regular file\|upload/file path=test`|234|||

## Ansible 迭代器

[Linope 原始记录](live/03-Ansible.json) · [DSH 工具事件](../dsh-swe/03-Ansible-IRL1qg/events.jsonl) · [DSH 原始计时](../dsh-swe/predictions/03-Ansible.json)

### Linope 离线回放 · 9 次调用

|轮次|工具|主要参数|调用耗时|本轮工具耗时|备注|
|---:|---|---|---:|---:|---|
|1|process_list|—|42|42||
|2|process_start|`capability=tools.read`|224|256||
|2|process_start|`capability=tools.grep`|256|||
|2|process_start|`capability=tools.list_dir`|256|||
|3|ping|`pid=3`|52|139||
|3|ping|`pid=4`|97|||
|3|ping|`pid=5`|139|||
|4|read|`file_path=lib/ansible/executor/play_iterator.py`|135|135||
|5|grep|`include=*.py path=. pattern=set_(run\|fail\|state)_?state_for_host\|set_state_for_host\|set_run_state_for_host\|set_fail_state_for_host`|26659|26659|返回 0|

### DSH 原始会话 · 8 次调用

|轮次|工具|主要参数|调用耗时|本轮工具耗时|备注|
|---:|---|---|---:|---:|---|
|1|read|`file_path=lib/ansible/executor/play_iterator.py`|86|177||
|1|grep|`pattern=_host_states path=lib/ansible/executor/play_iterator.py`|174|||
|2|grep|`pattern=AnsibleAssertionError path=lib/ansible/executor`|238|3636||
|2|grep|`pattern=set_state_for_host\|set_run_state_for_host\|set_fail_state_for_host path=.`|3635|||
|3|grep|`pattern=class AnsibleAssertionError\|AnsibleAssertionError path=lib/ansible`|610|619||
|3|grep|`pattern=_host_states\|set_run_state\|set_fail_state path=test include=*.py`|616|||
|4|read|`file_path=test/units/executor/test_play_iterator.py offset=380 limit=130`|51|53||
|4|read|`file_path=lib/ansible/executor/play_iterator.py offset=450 limit=10`|49|||


