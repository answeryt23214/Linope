# Checks

Use Node.js 24 and a stable Rust toolchain. `npm run check` checks the disconnected boundary, Rust formatting/Clippy/tests, capability build/tests, desktop types and production build.

Individual gates are `node scripts/check-offline.mjs`, `node ci/kernel_ci/check.mjs`, and `node ci/capability_ci/check.mjs`. `node ci/connection_ci/check.mjs` verifies that removed connection entrypoints remain absent.

The old Python plugin generator, adapter checks and session/peer integration gate are removed. `kernel_ci/generate_rust_fixtures.py` is an optional historical data-generation utility; normal builds, tests and released capabilities do not invoke it. Existing Rust fixtures remain static data.

Run native sandbox/terminal checks on each actual target platform. A Windows result does not validate Linux or macOS runners. Docker and MCP tests use local replacements and do not require a live Docker daemon or paid model API.
