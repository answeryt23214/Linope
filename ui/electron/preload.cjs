const { contextBridge, ipcRenderer, webUtils } = require("electron");
contextBridge.exposeInMainWorld("linopeDesktop", {
  desktop: { presented() { ipcRenderer.send("ui:presented"); } },
  files: { pathFor(file) { return webUtils.getPathForFile(file); }, open(filePath) { return ipcRenderer.invoke("files:open", filePath); } },
  kernel: {
    connect() { return ipcRenderer.invoke("kernel:connect"); },
    call(method, params) { return ipcRenderer.invoke("kernel:call", method, params); },
    openLogs() { return ipcRenderer.invoke("logs:open"); },
    subscribe(listener) {
      const channel = (_event, payload) => listener(payload);
      ipcRenderer.on("kernel:event", channel);
      return () => ipcRenderer.removeListener("kernel:event", channel);
    },
  },
});
