const path = require("node:path");

function pluginWindowOptions(identity) {
  return {
    title: identity.title || identity.instanceId,
    webPreferences: {
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      partition: `persist:plugin-${identity.instanceId}`,
      preload: path.join(__dirname, "plugin-preload.cjs"),
    },
  };
}

function pluginFileAllowed(root, file) {
  const base = path.resolve(root);
  const resolved = path.resolve(file);
  return resolved === base || resolved.startsWith(base + path.sep);
}

function createPluginWindow(identity) {
  const { BrowserWindow } = require("electron");
  const window = new BrowserWindow(pluginWindowOptions(identity));
  window.webContents.on("will-navigate", (event) => event.preventDefault());
  window.on("closed", () => {
    if (typeof identity.onClose === "function") identity.onClose(identity.instanceId);
  });
  return window;
}

module.exports = { pluginWindowOptions, pluginFileAllowed, createPluginWindow };
