const { contextBridge, ipcRenderer, webUtils } = require("electron");
contextBridge.exposeInMainWorld("linopeDesktop", {
  desktop: { presented() { ipcRenderer.send("ui:presented"); } },
  files: { pathFor(file) { return webUtils.getPathForFile(file); }, open(filePath) { return ipcRenderer.invoke("files:open", filePath); } },
});
