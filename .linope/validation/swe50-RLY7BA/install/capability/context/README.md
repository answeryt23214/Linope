# Context functions

Sliding-window, semantic and summary compression remain separate static TypeScript modules. Import typed functions directly and pass estimators, predicates, redactors, memory/model callbacks and progress explicitly. Group `load` entrypoints accept kind `context` and `{operation, args}`. No Python source discovery, PID, Rust command or global session is used.

See [capability API](../README.md) and each compression group's function documentation.
