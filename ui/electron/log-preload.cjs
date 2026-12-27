const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("linopeLogs", {
  query(params) {
    return ipcRenderer.invoke("logs:query", params ?? {});
  },
  detail(params) {
    return ipcRenderer.invoke("logs:detail", params ?? {});
  },
  status() {
    return ipcRenderer.invoke("logs:status");
  },
});
