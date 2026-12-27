# resource

English | [中文](README.cn.md)

This directory defines the `linope resource` command. `resource serve` and `resource stop` name whether the local resource page should start or stop. The resident kernel starts the HTTP server. Page links, the `409` for a stale link, and the HTTP handler live in [`kernel/hypermedia`](../../hypermedia/README.md). The command returns structured facts; the host decides how to show them.

## `resource serve`

`resource serve [--host 127.0.0.1] [--port 0]` starts the resource server inside the resident kernel and returns the host and port. It remains available after the client closes until `resource stop` or kernel shutdown.

| Flag | Default | Meaning |
|---|---|---|
| `--host` | `127.0.0.1` | Bind address. `ResourceServer::bind` accepts only `127.0.0.1`, `localhost`, and `::1`. |
| `--port` | `0` | TCP port. `0` asks the operating system for a free port. A value outside `0`–`65535` is a usage error. The terminal host exits 2. |

These cases raise. The terminal host prints the message and exits 2:

- `--host` is not one of the three loopback names (`ValueError`)
- the resolved store is a `memory:` store (`ValueError`)
- `http-server.json` already records a running server for that store (`RuntimeError`)
- the socket cannot be opened (`OSError`)

## Display bytes

The kernel does not copy process standard error into a window. Command results remain structured values returned to the host.
