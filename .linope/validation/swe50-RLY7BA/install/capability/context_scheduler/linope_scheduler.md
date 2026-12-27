# Linope 上下文查询

`context_scheduler` 和 `context_scheduler.linope_scheduler` 共用一个查询入口。普通查询返回有序消息数组。使用 `with model` 时，插件组装 `{messages, tools}`，由内核调用已配置的模型，并按需执行原生工具请求。插件只读取记忆。获准追加记忆后内核提交一次最终问答，上下文数组和中间工具结果不作为助手回答写入。

## 终端示例

先运行 `process start context_scheduler.linope_scheduler`，将下方的 6 换成实际进程号。前两条命令无需模型。第三条先用 `model use model.openai_chat_model` 配置模型。

```text
load tool 6 -- 需要查看当前目录
load tool 6 -- {"question":"需要查看当前目录","extra_prompt":"只列出文件名","catalog":[{"id":"tools.find"}]}
load tool 6 with model chat/message -- 继续查看
```

`with model` 开启推理，后面的历史选择器可省略。内核会按授权读取本次历史快照。`chat/message` 选择已有的消息。只有历史记录足够时才使用具体范围，例如 `chat/message/0-5` 需要至少六条消息，越界会被拒绝。省略标记或写 `no model` 时直接返回上下文。`model run` 只推理一次。模型正文中的命令不执行。

## 模型工具调用

源 LP 的 `model_input: true` 声明该进程组装模型输入，别名沿用同一份声明。普通进程即使返回包含 `messages` 或 `tools` 的对象，内核也只把它当作用户数据。

内置工具的说明来自 `identity.md`，插件声明来自 LP。内核把可启动的能力列入 `process_start`，将已有就绪进程的函数按原名放进 `tools`。模型用 `process_list({})` 查询进程，也可使用启动结果中的 PID。调用 `read({"pid":8,"with_model":true,"file_path":"README.md"})` 时，内核检查进程 8 和它的 LP 参数，只把 `{"file_path":"README.md"}` 交给它。内核不会自动选 PID。

内核按 `tool_call_id` 收齐同轮结果。混合调用时，`with_model:false` 的实际结果只放在调用端的 `tool_results`，模型收到“结果未回传”。全部为 false 时直接结束。取消、超时或模型出错后停止。

## 普通查询的工具详情

需要工具详情时，由调用方先启动工具，再在本次查询中指定 `disclosed`。可用 `process list` 检查进程号。

```text
process start tools.read
load tool 6 -- {"question":"查看自述文件","disclosed":["tools.read"]}
```

只有工具仍可见、已就绪且具有有效进程号时，调度器才会向内核申请该工具 LP 中的公开说明，并填入当前进程号。工具退出后重新查询，或下次省略 `disclosed`，详情就会消失。返回的命令示例供调用方参考。若说明没有展开，先确认工具已启动且进程号仍有效。

## 接口约定

使用 `createCapability(name, context).load(kind, body, params)`。支持 `context`、`tool` 和 `message`。正文可直接传问题，或传查询对象。可省略 `operation`，若指定则必须为 `query`。

| 字段 | 用途 |
|---|---|
| `question` | 本次问题，可包含图片等多模态内容。省略时只返回已有上下文。 |
| `messages` | 显式提供本次已选消息，跳过记忆读取。可另传问题。 |
| `extra_prompt` | 只附加到本次系统提示的文本。两个入口申请 `memory.read` 和 `memory.append`。获批后，内核现有路径可以写入本轮问答，也可以用 `forever` 或 `for` 加载提示词文件。 |
| `catalog` | 可选工具目录。通过内核运行时按所列 ID 缩小实时目录范围，空数组表示不显示工具。直接调用且无内核连接时，由调用方提供授权的 `id`、`purpose`、`pid`、`ready`、`disabled`。 |
| `disclosed` | 本次要展示详情的工具 ID 数组。默认只展示名称和简述。 |

通过内核调用时，查看范围使用命令中的历史选择器。进程内调用时传 `params.selector`。未提供 `messages` 时需要 `memory.read`。历史按读取顺序组装，保留工具关联、来源和多模态内容。内核继续负责授权、结果隔离和资源调度。

## 验证

在项目根目录运行 `npm run build:capability`，再运行 `node --test capability/dist/context_scheduler/tests/linope_scheduler.test.js`。使用已编译的内核运行 `node scripts/check-scheduler.mjs` 和 `node scripts/check-scheduler-concurrency.mjs`，验证授权后的记忆写入、工具披露、并发隔离和独立的工具路由。
