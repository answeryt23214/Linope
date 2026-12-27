# 进程与提示词文件

[English](README.md) | 中文

`process start <capability>` 按安装目录的能力声明启动子进程，等待认证与就绪。`--count` 可启动多份，`--change topic=value` 设置启动参数，`--max-runtime-seconds` 限制运行时长，`--once` 在一次业务调用结束后关闭进程。模型通过 `model use` 配置。

用 `process list` 查当前逻辑 PID。以下示例假设目标进程为 6。

```text
process list
load tool 6 forever -- 1 identity.md
load tool 6 fe -- 2 rules.md
load tool 6 for 30m -- 3 temporary.txt
load tool 6 with model -- Hello
process show 6
load tool 6 forever -- replacement.json !
process stop 6
```

`load tool <pid> -- <正文>` 发送普通请求。省略标记或指定 `no model` 时直接返回。`with model` 将结果交给已配置的模型，后面可以附带历史选择器，例如 `with model chat/message`。模型通过 `process_list` 或启动结果获知 PID。插件调用必须传 `pid` 和 `with_model`，内核移除这两个字段后再投递正文。混合调用时，模型只收到允许回传的结果和其余调用的占位文字。全部不回传时直接结束。`ask <pid> -- <任务>` 需要恰好一个其他活跃业务进程作为发送方。`ping <pid>` 查询就绪状态。`list`、`show`、`trace` 可省略 `process` 前缀。

## 文件生命周期

- `forever` 和 `fe` 持续到当前实例结束。`for` 接受正整数及秒、分、时、天、周单位，例如 `30s`、`30m`、`2h`、`3d`、`1w`，也支持 `sec`、`min` 和完整英文单复数。
- 管理员只能加载沙箱允许读取的工作区 `.md`、`.txt` 和 `.json`。目标须有私有 system 记忆的读取和追加权限。受保护路径、凭据文件和链接不可用。
- 文件内容按加载时的快照保存。新文件默认追加，位置从 1 开始。同一路径更新内容和有效期。末尾的 ` !` 替换全部动态文件，保留默认提示词和历史消息。
- 加载只返回元数据，无模型调用和额外用户消息。默认提示词排在动态文件之前，后面依次为历史和当前输入。到期后的下一次读取、查看或新对话会移除文件并发送一次 `memory.expired`。已经开始的推理继续使用原上下文。
