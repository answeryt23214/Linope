# Process communication

English | [中文](README.cn.md)

The scheduler sends each request through the target instance's bound `Channel`. Threads share a connection and correlate replies by request ID. Model workers and the scheduler exchange requests and completions through in-memory queues.

A conversation thread reads an authorized snapshot, prepares the model input and releases its model core while tools run. The kernel pairs replies by tool call ID, restores the original order and resumes the thread once. The model can use [process_show](../hypermedia/README.md) to request more context. Private results go only to the caller.

| Module | Responsibility |
|---|---|
| [identity.rs](identity.rs) and [session.rs](session.rs) | Authentication, sessions, questions and event cursors |
| [broker.rs](broker.rs) | Correlation, cancellation and duplicate handling |
| [channel.rs](channel.rs) | Channel interfaces and `MemoryChannel` for process memory |
| [page.rs](page.rs) | Links for authorized operations |
| [Host transport](../runtime/host/transport.rs) | Local JSON-RPC over loopback TCP |
| [Session dispatch](../runtime/rpc/transport.rs) | Connection binding, bidirectional requests and disconnects |

Administrators authenticate with a mutual challenge using the workspace secret. Plugins receive single-use credentials on standard input. Delivery requires no session directories, startup files or file polling. The archive worker writes records, the index and Git revisions asynchronously. A full queue, a write failure or an abrupt shutdown can leave gaps. Archive errors emit `archive.failed` without re-running any tool.
