const { app, BrowserWindow, ipcMain, screen, shell } = require("electron");
const path = require("node:path");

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

ipcMain.handle("files:open", (event, filePath) => {
  assertWindow(event);
  if (typeof filePath !== "string" || !filePath.trim() || filePath.includes("\0")) {
    throw new Error("missing path");
  }
  return shell.openPath(filePath);
});

app.whenReady().then(createWindow);

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});
