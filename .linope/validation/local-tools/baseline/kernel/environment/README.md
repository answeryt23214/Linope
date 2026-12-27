# Native execution environment

`KernelEnvironment` retains explicit shell, identity, policy, filesystem and lifecycle records. The kernel owns these Rust mechanisms and does not change its own cwd for a capability.

The Python sandbox bridge and serialized room/RPC connection are removed. `confine.rs` now reports `CapabilityNotConnected` when external confinement is required; danger-full-access has no confinement wrapper. File/secret mechanisms and platform lifecycle helpers remain independently testable.

Node capability sandbox implementations live in `capability/sandbox`, with explicitly injected dependencies. No connection to that package is made in this migration.
