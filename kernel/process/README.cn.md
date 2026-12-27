# process/ — 一个 pid，一份资源记录

[English](README.md) | 中文

`pid.rs` 为当前工作区分配逻辑 PID。0 留给内核，普通进程与模型、工具、沙箱等内部服务从 1 递增。失败可留下空号，退出后同一代次不复用。重启从 1 开始，实例 ID 含内核代次，私有资源和消息按实例隔离。宿主子进程由进程句柄和 OS PID 管理。

| 目录 | 职责 |
|---|---|
| [`process_creat/`](process_creat/README.cn.md) | 解析能力名，并打包一份 `ProcessActivation` |
| [`process_runtime/`](process_runtime/README.cn.md) | 原生适配器契约与协议处理；插件加载留在能力层 |
| [`process_manager/`](process_manager/README.cn.md) | 一个 `CapabilityProcess` 的生存期 |

## 契约

本目录里的文件拥有记录。启动命令在 [`kernel/command/process`](../command/process/README.cn.md)。四种资源在 [`kernel/resource`](../resource/README.cn.md)。

| 文件 | 职责 |
|---|---|
| `profile.rs` | 读取能力表中的纯数据声明和允许的变更；不导入插件或读取模型卡片。 |
| `declaration.rs` | `ProcessDeclaration` 是非模型进程的创建输入：能力、资源声明和 `settings`。模型 provider、模型 id 和温度由 model_core 的卡片配置管理。`append_chosen` 加上画像尚未声明的种类；已经存在的种类保持画像所写的内容。`stamp_memory_space` 把 `--change space=` 抄到记忆声明上。 |
| `reconcile.rs` | `start` 解析外部沙盒策略，启动 OS 子进程、编译声明并绑定租约，再发送 activation。失败时终止子进程、归还租约并丢弃记录。 |
| `resource_record.rs` | 每个 pid 一份内存账户。状态为 `opening`、`ready`、`closing` 或 `closed`。 |
| `ledger.rs` | 这些账户的一份文件副本，默认 `.linope/processes.json`。调用结果和文件正文不进入该文件。 |

## 模型可以使用哪些工具

[`capability/tools`](../../capability/tools/README.cn.md) 下的文件夹只决定文件放在哪里。这一页提供哪些命令，由 [`kernel/communication/page.rs`](../communication/page.rs) 按进程配置里的工具名单生成。内核不按工具名改成只读。

沙盒模式和访问范围在 [`capability/sandbox`](../../capability/sandbox/README.cn.md)。工具画像声明模式，运行时由 sandbox policy 解析 `scope` 和 roots；`cwd` 只是启动提示。`reconcile.rs` 把策略随 activation 传给房间。[`kernel/environment`](../environment/README.cn.md) 执行策略返回的路径和模式：只读房间拒绝写文件，受约束的模式按策略包装外部命令。

先分配逻辑 PID 和实例 ID，绑定资源并准备启动凭据，再启动宿主子进程。认证及就绪通知完成后可接受业务命令。

`kernel/resource` 里的 `compile_declaration` 把种类和身份哈希成实体键。调用参数留在 `call_params`，不会变成另一个实体。一个种类保持独占，直到这次启动在 `shared` 里点名它。关闭记录会归还其上的每一份租约。池在没有任何记录仍占用某个实体时卸载它。
