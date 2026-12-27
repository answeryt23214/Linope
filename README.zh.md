# Linope

Linope 使用 Rust 工作区内核，通过已认证的本机 JSON-RPC 通道连接 TUI、Electron 和 Node.js 24 能力进程。终端和桌面端共享进程、授权资源与任务状态。

对话进程在内存里持有实时上下文。模型按链接发出 `process_show` 工具调用，内核执行 `process show` 补读指定内容。对话进程退出时释放工具原文。记录、索引和 Git 在后台写入，失败时会发出 `archive.failed` 事件，历史记录可能有缺失。

宿主使用本机回环 TCP 连接。请妥善保管工作区的长期凭据 `.linope/access.key`。插件通过标准输入接收一次性启动凭据。会话、请求和回复的传递均不依赖落盘。

上下文调度器按授权范围读取记忆，返回本次上下文。加上 `with model` 后，内核负责调用模型、执行工具和继续推理。

## 构建和启动

```powershell
npm ci
npm ci --prefix capability
npm ci --prefix ui
npm run build:capability
cargo build --release --manifest-path kernel/Cargo.toml --locked
npm run build --prefix ui
node tui/bin.js
```

每个插件以一个 `.lp` 文件交付到 `plugins/`。受版本管理的原包放在插件源码旁。内核启动时扫描该受信任安装目录并建立索引，仅在调用方请求时启动插件。新增或移除插件无需修改内核或集中注册表。缺少声明的共享运行时时，只把受影响的插件标为不可用。

全局链接已安装时可以直接执行 `linope`，桌面入口为 `linope desktop`。从目标工作目录启动，或传入 `--workspace <目录>`。首次启动自动创建工作区内核，关闭界面会保留内核和已接受的任务。

```text
process start context_scheduler.linope_scheduler
process list
load tool <PID> -- {"question":"查看当前目录","extra_prompt":"仅列出文件名"}
```

上下文查询不需要启动模型。它返回消息列表，保留按需展开的工具说明，不执行命令。可以用 `forever` 或 `for` 向进程加载提示词文件。通过 `model use model.openai_chat_model` 配置模型后，用 `load tool <PID> with model -- 查看当前目录` 发起推理。工具声明通过 `tools` 传入，模型自行选择 PID。获准追加记忆时，内核只写入一次最终问答。`model run` 仅推理一次。

将 `<PID>` 替换为启动结果中的逻辑进程号。也可从 PowerShell 执行 `linope process list` 和 `linope load tool <PID> with model -- "消息"`。

模型凭据从已有环境文件加载，模型进程按授权解析凭据。`model.openai_chat_model` 使用 OpenAI 兼容接口，仓库默认卡指向 DeepSeek。可以通过 `model use ... --change base_url=<地址> --change model=<模型>` 配置自己的服务。

终端支持 `/cancel`、`/answer <问题ID> <回答>`、`/help`、`/quit`。桌面端选择或新建进程会话后发送消息，模型设置和用户问答通过受限 Electron 桥接提交。

### 长任务的超时与重试

内核不限制整次作答的执行时间。`load`、`ask` 和 `model run` 可以持续等待排队、推理和工具执行。用户可以主动取消，客户端也可以显式指定更短的等待时间。工具仍按自己的超时设置执行。

单次模型调用保留 300 秒预算。收到首个响应数据帧前遇到临时网络故障时，模型插件依次等待 0.5、1、2 秒再重试，和参数修正共用最多 4 次请求。取消、鉴权失败或已收到部分输出时不会重发。

## 内核管理和验证

```powershell
linope kernel status
linope kernel stop
linope kernel start
npm run check
```

启动器选择最近构建的 debug、release 或打包内核。正在运行的内核继续使用启动时的版本，升级后需在任务结束后重启。`status` 和 `stop` 只访问已有内核。

验证包括 Rust 测试、能力测试、本机通信、真实终端入口、上下文查询、独立的本地模拟模型与工具调用和 Electron 页面连接，无须付费模型密钥。插件无法启动时，检查安装目录 `plugins/` 中是否有对应 `.lp`、包是否完整，以及声明的共享运行时是否可用。工具详情只在调用方启动该工具并在 `disclosed` 中点名后展开。

详见[调度器接口](capability/context_scheduler/linope_scheduler.md)和[能力接口](capability/README.cn.md)。Windows 验证结果适用于本机环境。

## 运行日志

`log runtime` 和桌面「设置 → 运行日志」共用 `context.search` 的诊断视图。查询按请求合并计时、调用关系和诊断事件，不把结果写回业务归档。诊断分卷位于 `.linope/file_system/diagnostics/<kernel_epoch>/`，只轮转、不自动删除。旧的 `log`、`log <pid>` 和 `trace <pid>` 保持原语义。
