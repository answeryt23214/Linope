# load_balancing

[English](README.md) | 中文

用户或模型通过 `process list` 查询获准访问的实例，用 `process start <capability>` 申请新实例。调用工具时必须指定已就绪的 PID。内核检查调用方的实例授权和工具自身的资源授权。

- [hints.rs](hints.rs) 解析 LP 的调度声明。默认串行。声明 `thread_safe: true` 且省略 `capacity` 后，同一进程可以并发处理请求。显式容量、上下文预算和资源冲突仍然生效。
- [routing.rs](../runtime/invocation/routing.rs) 只在指定实例上排队。重试时重新检查授权。实例失效或授权撤销时该请求失败。
- [relieve.rs](relieve.rs) 依据压力在现有进程的线程表中增加 Task。
- [inflight.rs](inflight.rs) 根据往返耗时估算在途请求上限。[模型核心调度](../scheduler/model_core) 负责把就绪的推理请求分配给可用核心。
