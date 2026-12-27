# run_code

`run_code_plugin.ts` accepts kind `tool` with `{code, description, timeoutMs?}`. Code is TS/JS; default timeout is 60000 ms. It transpiles to JavaScript and executes using the standalone Pi Codemode QuickJS worker.

```typescript
const answer: number = await tools.double({value: 21});
text(answer);
return {answer};
```

The caller explicitly supplies `context.tools.list/call`. Recursive `run_code` is not exposed. Results preserve `{success, logs, result}`; failures include an error and VM failure kind. Cancellation reaches awaited tools and VM workers are closed. File/process access goes through injected tools. No Python runtime is used.
