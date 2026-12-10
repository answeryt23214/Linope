# environment

English | [中文](README.cn.md)

The Rust owner passes an explicit `KernelEnvironment` to each process. It does not change the kernel cwd or keep kernel state in a global Python room. External Python capabilities receive a serialized snapshot and request privileged operations through the existing adapter's RPC proxies.

`room.rs`/`current.rs` assemble that context; `shell.rs` carries identity/cwd/environment references. `policy.rs` and `lifecycle.rs` compare host deadlines, memory samples and heartbeat times. `filesystem.rs`, `mount.rs` and `file_io.rs` authorize canonical paths, read-only roots, symlinks and file operations. `identity.rs` selects named secrets and scrubs child environments. `compute.rs` creates permits and captures subprocess output/timeouts. `sandbox_vocab.rs` and `confine.rs` call the external sandbox gate. `host_adapter.rs` provides best-effort host limits; `session_mode.rs` stores session mode facts.

Sandbox policy remains in [capability/sandbox](../../capability/sandbox/README.md). Confined commands fail closed without a usable runner. Host limits are separate from virtual memory pages. Operations derive their identity from the actual capability connection.

Windows execution is verified; Linux/macOS host adapters require validation on their platforms. See [migration results](../../docs/kernel-rust-migration.cn.md).
