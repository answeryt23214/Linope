use crate::{
    KernelError, Result,
    file_system::message::{FileMessage, PROTOCOL},
};
use serde_json::{Value, json};
use std::{
    path::Path,
    process::{Command, Stdio},
    time::{Duration, Instant},
};

use super::transport::{key, ports, proof, receive, send};
use std::{
    io::BufReader,
    net::{SocketAddr, TcpStream},
};
struct Client {
    reader: BufReader<TcpStream>,
    epoch: String,
    next: u64,
}
impl Client {
    fn call(&mut self, method: &str, params: Value) -> Result<Value> {
        self.next += 1;
        let mut msg = FileMessage::request(json!(self.next), method, params);
        msg.kernel_epoch = self.epoch.clone();
        send(self.reader.get_mut(), &msg)?;
        let reply = receive(&mut self.reader)?;
        if reply.id != msg.id || reply.method.is_some() {
            return Err(KernelError::value("Unexpected reply"));
        }
        if let Some(error) = reply.error {
            return Err(KernelError::runtime(error.message));
        }
        Ok(reply.result.unwrap_or_default())
    }
}
fn connect(workspace: &Path) -> Result<Client> {
    let key = key(workspace, false)?;
    for port in ports(&key) {
        let addr = SocketAddr::from(([127, 0, 0, 1], port));
        let Ok(stream) = TcpStream::connect_timeout(&addr, Duration::from_millis(100)) else {
            continue;
        };
        if let Ok(c) = handshake(stream, &key, workspace) {
            return Ok(c);
        }
    }
    Err(KernelError::runtime("The workspace kernel is not running"))
}
fn handshake(mut stream: TcpStream, key: &str, workspace: &Path) -> Result<Client> {
    stream.set_read_timeout(Some(Duration::from_millis(1500)))?;
    stream.set_write_timeout(Some(Duration::from_secs(5)))?;
    let client = crate::resource::lease::random_hex(16);
    send(
        &mut stream,
        &FileMessage::request(
            json!(0),
            "hello",
            json!({"protocol":PROTOCOL,"role":"admin","nonce":client}),
        ),
    )?;
    let mut reader = BufReader::new(stream);
    let challenge = receive(&mut reader)?;
    let nonce = challenge.params["nonce"].as_str().unwrap_or("");
    let epoch = challenge.params["epoch"].as_str().unwrap_or("");
    if !nonce.starts_with(&client)
        || nonce.len() != 64
        || epoch.is_empty()
        || challenge.params["proof"] != proof(key, "server", nonce, epoch)
    {
        return Err(KernelError::permission("Workspace kernel proof failed"));
    }
    let mut conn = Client {
        reader,
        epoch: epoch.into(),
        next: 0,
    };
    let hello = conn.call(
        "hello",
        json!({"protocol":PROTOCOL,"role":"admin","credential":proof(key,"client",nonce,epoch)}),
    )?;
    if hello["workspace"]
        .as_str()
        .and_then(|p| std::fs::canonicalize(p).ok())
        != Some(workspace.canonicalize()?)
        || hello["protocol"] != PROTOCOL
        || hello["kernel_epoch"] != epoch
        || hello["connection_id"].as_str().is_none_or(str::is_empty)
    {
        return Err(KernelError::runtime("Workspace kernel handshake failed"));
    }
    // The handshake timeout must not limit the lifetime of a command.
    conn.reader.get_ref().set_read_timeout(None)?;
    Ok(conn)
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
fn ensure(workspace: &Path) -> Result<Client> {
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
        return client.call("context.search", params);
    }
    // Standalone workspace administration has no process turn to archive.
    let control =
        matches!(argv.first().map(String::as_str), Some("create")) || argv == ["process", "list"];
    client.call("command.execute", json!({"argv":argv,"control":control}))
}

pub fn admin_call(workspace: &Path, method: &str, params: Value) -> Result<Value> {
    connect(workspace)?.call(method, params)
}

pub fn status(workspace: &Path) -> Result<Value> {
    admin_call(workspace, "kernel.ping", json!({}))
}
pub fn stop(workspace: &Path) -> Result<Value> {
    admin_call(workspace, "kernel.stop", json!({}))
}
