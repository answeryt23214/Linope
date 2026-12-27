# resource

[English](README.md) | 中文

这里定义 `linope resource` 命令。`resource serve` 和 `resource stop` 只描述要启动或停止本机资源页。真正启动 HTTP 服务的是常驻内核，页面和请求处理在 [`kernel/hypermedia`](../../hypermedia/README.cn.md)。命令返回结构化事实，由宿主决定怎么显示。

## `resource serve`

`resource serve [--host 127.0.0.1] [--port 0]` 在常驻内核内启动资源服务并返回地址和端口。关闭客户端后服务继续运行，直到执行 `resource stop` 或关闭内核。

| 标志 | 默认 | 含义 |
|---|---|---|
| `--host` | `127.0.0.1` | 绑定地址。`ResourceServer::bind` 只接受 `127.0.0.1`、`localhost` 和 `::1`。 |
| `--port` | `0` | TCP 端口。`0` 让操作系统分配一个空闲端口。不在 `0`–`65535` 里是用法错误。终端宿主以退出码 2 结束。 |

下面这些情况会抛出异常。终端宿主打印这条消息，并以退出码 2 结束：

- `--host` 不是上面三个回环名字（`ValueError`）
- 解析出来的存储是 `memory:` 存储（`ValueError`）
- `http-server.json` 里已经记着这份存储有服务在跑（`RuntimeError`）
- 套接字打不开（`OSError`）

## 宿主事件

服务启动时返回结构化 `resource.started` 事实。内核不把进程标准错误复制到窗口，命令结果以结构化值交给宿主。
