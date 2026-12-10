# Kernel 纯 Rust 迁移验收

以 Git 提交 `b6263ff6` 为 Python 行为参考，已在现有目录内完成 Rust 替换。入口为 `kernel/lib.rs` 和 `kernel/main.rs`，没有创建 `src/`、`crates/`、平行内核或能力 SDK/runtime 目录。模型卡片仍在 `capability/`；Rust 安装的是解析后的有效配置，不移动卡片文件。

## 内核模型与保留的边界

LLM 被抽象为计算核。`Model` 保存有效卡片和占用状态，`Cores` 提供多个核，`Book` 保存 task 的 ready/wait/using 队列和核归属。一次推理调用是不可抢占的执行段；结束或失败后释放核，不自动重试。这里的时间切片是逻辑回合和等待边界，并不是按毫秒强行中断供应商推理。

进程以真实 OS pid 标识并持有租约；进程首线程与其它线程统一为 `Task`，共享 tgid，各有程序计数器、寄存器和状态。编号保持 `pid`、`pid.N`、`pid.tN`，状态变化直接输出 `task.step`。进程账本只存身份、声明、租约和房间摘要，不保存问答正文、PC 或寄存器。

“模型空转时处理更多内容”的机制基础是核占用记录、等待队列、完成邮箱和独立 task：空闲核可领取下一项任务，Book 的等待接口可释放逻辑核并在等待结束后排回队尾。普通命令仍走同步能力交换/直接 `model run` 路径；Drive 为显式登记的延迟回合提供并行执行。没有借此次迁移把未接通的等待接口自动接入全部命令，也没有增加推理抢占、自动压缩或进程树。

虚拟记忆由 scope、class、逻辑地址和进程私有页表组成；共享实体不等于共享页表，后加入者不补映射历史行。缓存 resident/unloaded 与持久正文分离，释放缓存不删除内容。memory/local 后端保留提示顺序、替换、期限、上下文预算及重开时清空页表的语义。HTTP 文件页的 resident/pinned/swapped、记忆缓存、租约和 task 状态分别管理。宿主工作集与内存上限也独立于虚拟页。

## 原目录交付

| 现有目录 | Rust 文件 | 已接入内容 |
|---|---:|---|
| `calculate/` | 2 | token/图片估算、system 记忆、核配置上下文上限、实际网络 channel 和 peer/activity 压力采样 |
| `command/` | 25 | 全部命令、解析、env 分流、同步与延迟回合边界、JSONL 服务、统一事件序号和结构化错误 |
| `communication/` | 5 | Channel/ServiceChannel、MemoryChannel、命令 offers、回复检查和模型页面 |
| `environment/` | 16 | 显式房间、路径/秘密授权、命令许可、外部沙盒包装、宿主限制/工作集与生命周期比较 |
| `hypermedia/` | 13 | HMAC opaque handle、链接选择、URI、文件/记忆/进程页面、真实回环 HTTP、状态转换和 marker 清理 |
| `load_balancing/` | 8 | Seat、容量与预算比较、两选一、扩缩、inflight 和 relieve；未启用算法不自动加入主路径 |
| `process/` | 23 | 能力表、activation、账本、真实子进程、统一管道读取、关联回包、反向命令、OS 身份、回收及启动回滚 |
| `resource/` | 15 | 注册、声明编译、实体键、租约/句柄/fencing、撤销、加载/卸载事件与 memory/local 后端 |
| `scheduler/` | 16 | 地址授权、页表、Book、核池、外部供应商 IPC、Drive 完成邮箱与路由 |
| `services/` | 2 | pid 集合、原子成员校验、服务记录和最低存活成员入口 |
| `thread/` | 3 | 统一 Task、线程表、独立寄存器、回合编号、进程关闭清理 |
| `trace/` | 4 | 原始命令、模型结果、进程活动、JSONL 回合日志与离线查询 |

另有根目录 `lib.rs`、`main.rs`、仅测试使用的 `test_support.rs`，合计 135 个 Rust 文件。`test-peer` 功能下的原生测试能力不参与默认发布构建。`target/` 为忽略的构建/依赖产物。

## 可执行程序与外部接入

```sh
cargo build --manifest-path kernel/Cargo.toml --release --locked
cargo install --path kernel --locked
linope-kernel help
linope-kernel server
```

`server` 保留 `{command,id}` 和 version 1 JSONL 事件。单次普通命令输出 `CommandResult`，错误退出码为 2，stdout 只输出结构化协议。单次 `resource serve` 启动后先报告实际 host/port，再保持服务直至 Ctrl+C；在 JSONL 会话中启动的 HTTP 服务随会话退出而关闭。`session`/`terminal` 交给原有外部终端能力处理。

安装根目录按 `LINOPE_ROOT`、可执行程序祖先、开发构建位置定位，能力表/卡片/安装资源据此读取；会话账本、活动、日志和后端配置保留 cwd 语义。将二进制搬离源码安装位置时，应设置 `LINOPE_ROOT` 为包含 `capability/programs.json` 的安装目录。`LINOPE_KERNEL` 可以指定二进制绝对路径。Python 包负责能力与宿主，已不打包 `kernel`。

外部 Python 能力继续使用 `program.py`、`process_adapter.py`、`door.py`。适配层仅保留声明数据、插件加载、协议编解码和 RPC 代理；文件/秘密/命令执行请求由实际连接身份在 Rust 中授权，不信任正文自报 pid。一个读取器分派普通请求和带 call_id 的 command_result，仍兼容旧 line 请求。connection、TUI、会话入口均已切换到原生程序，找不到原生程序时报错，不回退 Python 内核。

内核自身无需 Python；默认的外部 Python 沙盒/模型/工具能力仍需其解释器。`LINOPE_PYTHON` 指定这些外部能力的 Python，`LINOPE_MODEL_DRIVER` 和 `LINOPE_SANDBOX_GATE` 可指定 JSON argv 形式的外部协议程序。密钥按声明筛选并复制，子进程环境去除敏感变量；秘密副本在退出或失败时清理。

## 行为对照与测试

旧内核的 35 个测试文件、183 个测试函数已登记到 [行为组映射](kernel-python-test-map.json)。旧的对象/monkeypatch 用例合并为 Rust 单元、真实子进程和宿主集成用例；映射用于追踪行为，不代表逐行或分支覆盖率。

本次 Windows 验证结果：

- Rust：48 项单元测试、15 项真实进程集成测试通过；包含外部 Python 对话/模型协议/文件工具完整链路。
- 固定 Python 参考提交：183 项测试通过；74 组资源键、38 组 token 和 local 存储格式固定样本一致。
- 能力、connection、bindings 与能力 CI 回归：202 项通过、2 项跳过，另有 13 项 subtests 通过；跳过项为未安装的可选传输。
- 原生测试会话将 PATH 清空并将 Python 设置为不存在的程序，仍可完成原生 IPC、记忆、模型协议测试驱动与 HTTP。真实 Python 能力由能力表显式提供解释器。
- fmt、Clippy（含所有目标/测试功能）、原目录检查通过；删除后的边界门禁要求源码与缓存中不存在 Python 内核。

```sh
cargo fmt --manifest-path kernel/Cargo.toml --check
cargo clippy --manifest-path kernel/Cargo.toml --locked --all-targets --features test-peer -- -D warnings
# 设为实际可执行的 Python 路径，仅供外部能力集成用例使用
# Windows PowerShell: $env:LINOPE_TEST_PYTHON = (Get-Command python).Source
cargo test --manifest-path kernel/Cargo.toml --locked --features test-peer -- --include-ignored
python ci/capability_ci/check_kernel_untouched.py --kernel-migration
```

也可以运行 `python ci/kernel_ci/check_native.py --external` 汇总门禁（CI 需先安装 pytest/httpx/mcp）。普通能力改动仍使用 `check_kernel_untouched.py` 的默认保护；跨层迁移选项要求目录、无 Python 内核、外部导入边界和测试映射同时通过，没有直接关闭原检查。

Python 参考固定在 Git 提交中，不保留 kernel legacy 目录。对照生成器必须显式提供独立参考 checkout，并建议使用只读比较模式：

```sh
git archive b6263ff6 -o reference.tar
# 将归档解压到独立临时目录后：
python ci/kernel_ci/generate_rust_fixtures.py --reference-root /path/to/reference --check
```

`kernel/` 的 117 个生产和 35 个测试 Python 文件已删除；旧字节码也清除，源码统计排除 `target/` 构建产物。Linux/macOS 的身份、沙盒及宿主限制代码已保留对应实现，但本机没有完成这两个平台的实际运行验收；需要在各自平台运行同一门禁。此次未调用付费供应商 API，模型执行使用协议测试驱动，真实模型仅验证卡片解析。
