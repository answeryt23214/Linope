# tools.ask_user

现在能够使用 ask_user 工具，在需要确认、选择或缺少信息时，向用户提出简洁的问题。

当你使用这个工具的时候，你需要按照以下规则进行输出：

## Call

先启动工具：

```text
process start tools.ask_user
```

工具启动后，按下面的格式提问。把 `<pid>` 换成当前进程号，并填入问题内容：

```text
load tool <pid> -- {"questions":[{"id":"confirm","question":"<question>","options":[{"label":"<choice>"}]}]}
```

## Parameters

- `questions` (required): one or more items.
- Each item needs a stable `id` and a `question`.
- Optional: `header`, `multi_select`, `options` with `label` and optional `description`.

## Notes

The schema name used at call time is `ask_user_question`. If you recommend one option, put it first and append `(Recommended)` to that label. This is not a subagent `ask`.
