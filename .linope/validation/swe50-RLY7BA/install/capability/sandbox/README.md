# Process isolation and optional policy providers

English | [中文](README.cn.md)

The kernel owns process contexts, handles and leases. LP resources bound the request. The kernel rejects a self-declared `trusted` field. With no configured provider, only private process state and unshared private memory are available by default. An administrator can explicitly install independent permissions before launch or register an independent process with `authority: "admin"` through `process.launch` without a host command.

## Configuration

Build the packages and review the chosen provider. Use `Get-FileHash plugins/sandbox.policy.lp -Algorithm SHA256` for the bundled provider. Replace the placeholder in the workspace's `.linope/sandbox.json` with the reviewed package digest.

```json
{
  "provider": { "id": "sandbox.policy", "sha256": "<64 hex characters>" },
  "mode": "workspace-write"
}
```

The ID is configurable. An optional `ceiling` contains an ID, version and resource ranges. Protect administrator configuration, installation files and shared dependencies. Verify the digest after rebuilding. The kernel reads the selection at startup and launches the provider on demand.

## Enforcement

- The provider's `resolve` method handles launches, specific targets and renewals. Its private LP profiles define modes, sensitive paths and resource operations. Optional `profiles.subjects` entries restrict individual instances, capability IDs or a wildcard. Without subject rules the global template applies. Configure explicit limits before admitting untrusted packages.
- A process stop grant must identify the current target instance. A wildcard slot without targets requires a `resource.request` with its handle, the stop operation and the target instance ID. Fetch the new handle after approval.
- Only a complete single command from a finished model turn can start or invoke a writer. The caller needs the matching start and call grants and explicit paths. The writer also needs its own file permission. The context scheduler requests `memory.read` and `memory.append` in its LP; the kernel writes conversation memory only after that grant is approved.
- Read the current version with `policy.show`. Send `base_version` and mode or ranges to `policy.install`. The active provider can request review through `policy.changed`. Invalid candidates leave the previous policy in effect. Updates invalidate old handles before live instances refresh their resource lists.
- Provider loss suspends its grants. Recovery reviews live claims automatically and never replays writes or stops. Independent grants and private memory survive. Runtime changes last for the current kernel session. Record persistent limits in administrator configuration.

Direct host access requires OS isolation. Platform wrappers in `sandbox-local/` and `sandbox-windows-acl/` enforce supported command restrictions. Revocation cannot undo a completed write.
