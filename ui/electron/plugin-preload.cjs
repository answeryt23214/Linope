const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("linopePlugin", {
  call(method, params) {
    return ipcRenderer.invoke("plugin:call", method, params ?? {});
  },
});
