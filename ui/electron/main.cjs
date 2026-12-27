const { app, BrowserWindow, ipcMain, screen, shell } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const devUrl = process.env.VITE_DEV_SERVER_URL;
const PRESENT_TIMEOUT_MS = 1500;

function cursorWorkArea() {
  return screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
}

let mainWindow = null;

function createWindow() {
  const area = cursorWorkArea();
  const win = new BrowserWindow({
    x: area.x,
    y: area.y,
    width: area.width,
    height: area.height,
    backgroundColor: "#000000",
    autoHideMenuBar: true,
    show: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false,
      preload: path.join(__dirname, "preload.cjs"),
    },
  });
  win.setBounds(area);
  win.webContents.on("will-navigate", (event, url) => {
    if (url.startsWith("file:")) {
      event.preventDefault();
    }
  });
  mainWindow = win;
  let shown = false;
  const showWindow = () => {
    if (shown || win.isDestroyed()) {
      return;
    }
    shown = true;
    clearTimeout(presentTimer);
    ipcMain.removeListener("ui:presented", onPresented);
    win.show();
  };
  const onPresented = (event) => {
    if (event.sender !== win.webContents) {
      return;
    }
    showWindow();
  };
  const presentTimer = setTimeout(showWindow, PRESENT_TIMEOUT_MS);
  ipcMain.on("ui:presented", onPresented);

  win.on("closed", () => {
    clearTimeout(presentTimer);
    ipcMain.removeListener("ui:presented", onPresented);
    mainWindow = null;
  });

  if (devUrl) {
    win.loadURL(devUrl);
    return;
  }

  win.loadFile(path.join(__dirname, "../dist/index.html"));
}

function assertWindow(event) {
  if (event.sender !== mainWindow?.webContents) {
    throw new Error("unknown window");
  }
}

let kernelService = null;
let connecting = null;
const pluginClients = new Map();
async function clientModule() {
  return import(
    pathToFileURL(
      path.resolve(__dirname, "../../capability/dist/file_system/client.js"),
    ).href
  );
}
async function kernel() {
  if (connecting) return connecting;
  connecting = (async () => {
    const { KernelService } = await import(
      pathToFileURL(path.resolve(__dirname, "../../scripts/kernel-service.mjs"))
        .href
    );
    const service = new KernelService();
    kernelService = service;
    service.subscribe((event) => {
      if (mainWindow && !mainWindow.isDestroyed())
        mainWindow.webContents.send("kernel:event", event);
    });
    const snapshot = await service.connect();
    void service.watch();
    return service;
  })().catch((error) => {
    connecting = null;
    kernelService?.close();
    throw error;
  });
  return connecting;
}
ipcMain.handle("kernel:connect", async (event) => {
  assertWindow(event);
  const service = await kernel();
  return service.call("kernel.snapshot");
});
ipcMain.handle("kernel:call", async (event, method, params) => {
  assertWindow(event);
  const allowed = new Set([
    "secrets.set",
    "command.execute",
    "kernel.snapshot",
    "kernel.events",
    "kernel.cancel",
    "kernel.answer",
    "process.list",
    "policy.show",
    "context.search",
    "context.read",
  ]);
  if (!allowed.has(method)) throw new Error("Unknown management method");
  if (
    (method === "context.search" || method === "context.read") &&
    params &&
    params.view === "diagnostic"
  ) {
    throw new Error("diagnostic view is reserved for the log window");
  }
  return (await kernel()).call(method, params ?? {});
});
app.on("before-quit", () => kernelService?.close());
ipcMain.handle("plugin:open", async (event, identity) => {
  assertWindow(event);
  if (
    !identity ||
    typeof identity.instanceId !== "string" ||
    !identity.instanceId.trim()
  ) {
    throw new Error("missing plugin identity");
  }
  const { createPluginWindow } = require("./plugin-windows.cjs");
  const window = createPluginWindow({ ...identity, onClose() {} });
  if (identity.credential && identity.root && identity.epoch) {
    const module = await clientModule();
    const client = new module.KernelClient();
    await client.connect(identity.root, identity.epoch);
    await client.call("hello", {
      protocol: 2,
      role: "plugin",
      credential: identity.credential,
    });
    pluginClients.set(window.webContents.id, client);
    window.on("closed", () => {
      client.close?.();
      pluginClients.delete(window.webContents.id);
    });
  }
  return identity.instanceId;
});
ipcMain.handle("plugin:call", async (event, method, params) => {
  const allowed = new Set([
    "resource.list",
    "resource.operate",
    "kernel.answer",
    "kernel.snapshot",
    "context.search",
    "context.read",
  ]);
  if (!allowed.has(method)) throw new Error("plugin bridge refused");
  const client = pluginClients.get(event.sender.id);
  if (!client) throw new Error("plugin session is not bound");
  if (
    (method === "context.search" || method === "context.read") &&
    params &&
    params.view === "diagnostic"
  ) {
    throw new Error("diagnostic view is reserved for the log window");
  }
  return client.call(method, params ?? {});
});

ipcMain.handle("files:open", (event, filePath) => {
  assertWindow(event);
  if (
    typeof filePath !== "string" ||
    !filePath.trim() ||
    filePath.includes("\0")
  ) {
    throw new Error("missing path");
  }
  return shell.openPath(filePath);
});

let logWindow = null;
function assertLogWindow(event) {
  if (!logWindow || event.sender !== logWindow.webContents) {
    throw new Error("unknown log window");
  }
}
async function openLogWindow() {
  if (logWindow && !logWindow.isDestroyed()) {
    logWindow.show();
    logWindow.focus();
    return true;
  }
  logWindow = new BrowserWindow({
    width: 1100,
    height: 760,
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      preload: path.join(__dirname, "log-preload.cjs"),
    },
  });
  logWindow.on("closed", () => {
    logWindow = null;
  });
  if (devUrl) {
    await logWindow.loadURL(devUrl);
  } else {
    await logWindow.loadFile(path.join(__dirname, "../dist/index.html"));
  }
  return true;
}
ipcMain.handle("logs:open", async (event) => {
  assertWindow(event);
  return openLogWindow();
});
ipcMain.handle("logs:query", async (event, params) => {
  assertLogWindow(event);
  return (await kernel()).call("context.search", { ...(params ?? {}), view: "diagnostic" });
});
ipcMain.handle("logs:detail", async (event, params) => {
  assertLogWindow(event);
  return (await kernel()).call("context.read", { ...(params ?? {}), view: "diagnostic" });
});
ipcMain.handle("logs:status", async (event) => {
  assertLogWindow(event);
  return (await kernel()).call("context.search", { view: "diagnostic", limit: 1 });
});

app.whenReady().then(createWindow);

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
