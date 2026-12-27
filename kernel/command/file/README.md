# Workspace files and credentials

English | [中文](README.cn.md)

`create <path> [-- name=value]` creates parent directories and the file if needed. Omitting the assignment preserves existing contents. A single assignment updates or appends the named value and returns the path.

`load env <path>` updates workspace credentials after parsing the whole file. It returns the file path. Capabilities resolve allowed names through their granted handles. Closing a client preserves credentials in the running kernel. Reload them after a kernel restart.
