# Context compression

`sliding_window`, `semantic_compression` and `summary_compression` expose static TypeScript business functions. Callers supply token estimates, predicates, redactors, model calls and continuity policy. The group loader uses explicit `{operation,args}` rather than scanning source files or matching function signatures.

Functions use shared pure helpers and shallow-copy rewritten records. The kernel and frontend are not connected. See [context API](../README.md).
