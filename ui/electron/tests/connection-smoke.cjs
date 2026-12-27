const { app } = require("electron");
const assert = require("node:assert/strict");
const { writeFile } = require("node:fs/promises");
const path = require("node:path");
app.on("browser-window-created", (_event, win) => {
  win.on("show", () => win.hide());
  win.webContents.once("did-finish-load", async () => {
    try {
      const result = await win.webContents.executeJavaScript(`(async()=>{
        if(window.linopeLogs){
          const snap=await window.linopeLogs.status();
          return {log:true, snap, mounted:!!document.querySelector("#root")?.firstElementChild};
        }
        const api=window.linopeDesktop?.kernel;
        if(!api)throw new Error("Missing desktop bridge");
        const snapshot=await api.connect();
        const result=await api.call("command.execute",{argv:["process","list"],request_id:"electron_"+crypto.randomUUID()});
        return {epoch:snapshot.epoch,workspace:snapshot.workspace,processes:result,dom:document.body.textContent.length,mounted:!!document.querySelector("#root")?.firstElementChild};
      })()`);
      console.log("Desktop proof", JSON.stringify(result));
      assert(
        result.log
          ? result.mounted
          : result.epoch &&
              result.workspace &&
              Array.isArray(result.processes) &&
              result.mounted,
      );
      await writeFile(process.env.LINOPE_SMOKE_RESULT, JSON.stringify(result));
      console.log(
        "PASS Electron renderer, preload and main process share the workspace kernel",
      );
      app.exit(0);
    } catch (error) {
      console.error(error);
      app.exit(1);
    }
  });
});
setTimeout(() => {
  console.error("Electron connection smoke timed out");
  app.exit(2);
}, 20000).unref();
require("../main.cjs");
