# tools.deepseek

现在能够使用 DeepSeek 工具进行网页搜索。返回标题、链接和摘要。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.deepseek
```

工具启动后，按下面的格式发起搜索。把 `<pid>` 换成当前进程号，把 `<query>` 换成要查的内容：

```text
load tool <pid> -- {"query":"<query>","limit":5}
```

## Parameters

- `query` (required): at most 128 characters. Operators such as `site:` and `lang:` are sent as written.
- `limit`: integer from 1 to 10. Omitted means 5.
