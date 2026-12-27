# tools.run_code

现在能够使用 run_code 工具执行一段 TypeScript 或 JavaScript 异步函数体。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.run_code
```

工具启动后，按下面的格式运行代码。把 `<pid>` 换成当前进程号，并填入函数体和简短说明：

```text
load tool <pid> -- {"code":"<function body>","description":"<5 to 10 words>"}
```

## Parameters

- `code` (required): body of a TypeScript async function. `return` works.
- `description` (required): 5 to 10 words.
- `timeoutMs`: defaults to 60000.

## Notes

Call tools as `await tools.name({...})`. Answer with `text(...)` and/or `return <value>`. Only that comes back. Recursive `run_code` is not exposed.
