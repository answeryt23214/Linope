const assert = require("node:assert/strict");
const test = require("node:test");
const { pluginFileAllowed, pluginWindowOptions } = require("../plugin-windows.cjs");

test("plugin windows are sandboxed and do not inherit the main bridge", () => {
  const options = pluginWindowOptions({ instanceId: "plugin-a", title: "A" });
  assert.equal(options.webPreferences.sandbox, true);
  assert.equal(options.webPreferences.contextIsolation, true);
  assert.equal(options.webPreferences.nodeIntegration, false);
  assert.equal(options.webPreferences.partition, "persist:plugin-plugin-a");
  assert.equal(
    require("node:path").basename(options.webPreferences.preload),
    "plugin-preload.cjs",
  );
});

test("the log preload only exposes diagnostic reads", () => {
  const source = require("node:fs").readFileSync(
    require("node:path").join(__dirname, "../log-preload.cjs"),
    "utf8",
  );
  assert.match(source, /logs:query/);
  assert.match(source, /logs:detail/);
  assert.doesNotMatch(source, /command.execute/);
  assert.doesNotMatch(source, /process.launch/);
});

test("a plugin path cannot leave its approved root", () => {
  assert.equal(pluginFileAllowed("C:/plugins/alpha", "C:/plugins/alpha/index.html"), true);
  assert.equal(pluginFileAllowed("C:/plugins/alpha", "C:/plugins/beta/index.html"), false);
});
