# process_runtime

English | [中文](README.cn.md)

This directory defines the native adapter/protocol contract. The kernel does not load Python plugins. Existing capability-owned [program.py](../../../capability/program.py) and [process_adapter.py](../../../capability/process_adapter.py) load business plugins and encode/decode their wire protocol without importing a Python kernel.

`adapter.rs` defines `CapabilityAdapter` (`initialize`, `handle`, `shutdown`). `runtime.rs` supplies `serve` for activation/ready/load/ping/shutdown and correlated `command_result` replies. OS processes belong to [process_manager](../process_manager/README.md).

Tasks, resources, address authorization and ledgers remain native. One capability-side reader dispatches requests and reverse-command replies; waiting functions do not read stdin independently.
