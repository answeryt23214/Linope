# load_balancing

English | [中文](README.cn.md)

Users and models discover authorized instances with `process list` and request new ones with `process start <capability>`. Tool calls require an explicit ready PID. The kernel checks the caller's grant for that instance and the tool's own resource grants.

- [hints.rs](hints.rs) reads the LP scheduling declaration. Processes run serially by default. Setting `thread_safe: true` without `capacity` permits concurrent requests in one process. Explicit limits, context budgets and resource conflicts still apply.
- [routing.rs](../runtime/invocation/routing.rs) queues each call on its selected instance and checks authorization again before delivery. Losing the instance or authorization fails the request.
- [relieve.rs](relieve.rs) can add a Task to a process's thread table under pressure.
- [inflight.rs](inflight.rs) estimates an in-flight limit from round-trip times. The [model scheduler](../scheduler/model_core) assigns ready inference requests to available cores.
