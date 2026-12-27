# Windows ACL restricted-token backend

The TypeScript implementation uses Koffi for Win32 ACL/token/process APIs and keeps per-workspace write SIDs, disjoint private temp SIDs, command quoting and explicit Win32 errors. It is adapted from DeepSeek Harness; [MIT license](LICENSE.deepseek) is retained.

The internal `runner_plugin.ts` wraps only sandboxed commands, not kernel/frontend messages. It never launches a child unrestricted after an initialization failure. Workspace grants are standing cached ACEs; private temp grants are revoked and temporary directories removed on exit.

Enforcement remains partial: reads, network and process visibility are not restricted; ambient Everyone ACEs and NTFS hard links limit write confinement. Windows local tests cover read-only denial, permitted workspace writes, outside-write denial, path boundaries and quoting. Linux/macOS do not load Koffi bindings.
