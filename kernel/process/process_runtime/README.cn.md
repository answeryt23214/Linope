# process_runtime

[English](README.md) | 中文

本目录是 Rust 协议与适配器契约，不在内核加载 Python 插件。Python 插件仍由能力层原有 [program.py](../../../capability/program.py) 加载，[process_adapter.py](../../../capability/process_adapter.py) 负责能力侧协议编解码；它们不再导入 Python kernel。

`adapter.rs` 定义 `CapabilityAdapter`：`initialize`、`handle`、`shutdown`。`runtime.rs` 的 `serve` 为原生适配器处理 activation、ready、load、ping/pong 和 shutdown；`command_result` 保留结果、错误、thread，以及可选 call_id/error_type。实际 OS 子进程由 [process_manager](../process_manager/README.cn.md) 管理。

内核持有 task 表、资源池、地址授权与账本。外部适配器只加载业务插件、分派请求和发送通知。反向命令在父内核执行，关联回包由同一个能力侧读取器分派，等待函数不再直接读取 stdin。进程退出后由内核清理同组 task、租约及秘密副本。
