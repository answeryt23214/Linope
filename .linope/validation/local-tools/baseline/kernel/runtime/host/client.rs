use crate::{
    KernelError, Result,
    file_system::{mailbox::FileClient, message::PROTOCOL},
};
use serde_json::{Value, json};
use std::{
    path::Path,
    process::{Command, Stdio},
    time::{Duration, Instant},
};

fn connect(workspace: &Path) -> Result<FileClient> {
    let mut client = FileClient::open(workspace)?;
    let token = std::fs::read_to_string(workspace.join(".linope/admin.token"))
        .map_err(|_| KernelError::runtime("The workspace kernel is not running"))?;
    let hello = client.call(
        "hello",
        json!({
            "protocol": PROTOCOL, "role": "admin", "credential": token.trim(),
        }),
    )?;
    if hello["protocol"] != PROTOCOL
        || hello["kernel_epoch"] != client.epoch()
        || hello["connection_id"].as_str().is_none_or(str::is_empty)
    {
        return Err(KernelError::runtime("Workspace kernel handshake failed"));
    }
    Ok(client)
}

// A redirected CLI may itself own inheritable pipe handles on Windows.
// Stdio::null redirects the child's streams but doesn't exclude these extra
// handles, so the caller would wait for the long-lived service to close them.
#[cfg(windows)]
fn detach_pipes() -> Result<()> {
    use std::os::windows::io::{AsRawHandle, RawHandle};
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetFileType(handle: RawHandle) -> u32;
        fn SetHandleInformation(handle: RawHandle, mask: u32, flags: u32) -> i32;
    }
    const FILE_TYPE_PIPE: u32 = 3;
    const HANDLE_FLAG_INHERIT: u32 = 1;
    for handle in [
        std::io::stdin().as_raw_handle(),
        std::io::stdout().as_raw_handle(),
        std::io::stderr().as_raw_handle(),
    ] {
        // SAFETY: these are borrowed process stdio handles. They remain open.
        unsafe {
            if GetFileType(handle) == FILE_TYPE_PIPE
                && SetHandleInformation(handle, HANDLE_FLAG_INHERIT, 0) == 0
            {
                return Err(std::io::Error::last_os_error().into());
            }
        }
    }
    Ok(())
}

// Startup races are settled by the same workspace lock as TUI and Electron.
// Only discovery and authentication may be retried, never a business command.
fn ensure(workspace: &Path) -> Result<FileClient> {
    if let Ok(client) = connect(workspace) {
        return Ok(client);
    }
    let mut service = Command::new(std::env::current_exe()?);
    service
        .arg("serve")
        .arg("--workspace")
        .arg(workspace)
        .arg("--install")
        .arg(crate::process::process_creat::instances::repo_root()?)
        .current_dir(workspace)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    crate::environment::compute::hide_window(&mut service);
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        service.process_group(0);
    }
    #[cfg(windows)]
    detach_pipes()?;
    let mut child = service.spawn()?;
    let since = Instant::now();
    loop {
        std::thread::sleep(Duration::from_millis(60));
        match connect(workspace) {
            Ok(client) => return Ok(client),
            Err(e) if since.elapsed() >= Duration::from_secs(6) => {
                let status = child.try_wait()?;
                return Err(KernelError::runtime(format!(
                    "Cannot connect to workspace kernel ({status:?}): {e}"
                )));
            }
            Err(_) => {}
        }
    }
}

pub fn execute(workspace: &Path, argv: &[String]) -> Result<Value> {
    let mut client = ensure(workspace)?;
    if crate::command::log::is_runtime_query(argv) {
        let params = crate::command::log::runtime_params(&argv[2..])?;
        let result = client.call("context.search", params);
        client.close();
        return result;
    }
    // Standalone workspace administration has no process turn to archive.
    let control =
        matches!(argv.first().map(String::as_str), Some("create")) || argv == ["process", "list"];
    let result = client.call("command.execute", json!({"argv":argv,"control":control}));
    client.close();
    result
}

pub fn admin_call(workspace: &Path, method: &str, params: Value) -> Result<Value> {
    let mut client = connect(workspace)?;
    let result = client.call(method, params);
    if method != "kernel.stop" {
        client.close();
    }
    result
}

pub fn status(workspace: &Path) -> Result<Value> {
    admin_call(workspace, "kernel.ping", json!({}))
}
pub fn stop(workspace: &Path) -> Result<Value> {
    admin_call(workspace, "kernel.stop", json!({}))
}
