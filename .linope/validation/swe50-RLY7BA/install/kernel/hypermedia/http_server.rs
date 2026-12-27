use super::{representation_json::file_resource_payload, uri};
use crate::{KernelError, Result};
use serde_json::{Value, json};
use std::{
    net::TcpStream,
    path::{Path, PathBuf},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::Duration,
};
#[derive(Default)]
pub(crate) struct Access {
    pub sessions: std::collections::BTreeMap<String, Value>,
    pub records: Vec<crate::process::resource_record::ProcessResourceRecord>,
    pub disabled: std::collections::BTreeMap<String, String>,
}
pub(crate) type LiveAccess = Arc<std::sync::RwLock<Access>>;
pub struct ResourceServer {
    pub(crate) access: LiveAccess,
    server: tiny_http::Server,
    pub host: String,
    pub port: u16,
    pub locator: String,
    pub node_base: String,
    pub workspace: PathBuf,
    path: PathBuf,
    state_path: PathBuf,
    pub stopping: Arc<AtomicBool>,
}
pub struct HostedResourceServer {
    stopping: Arc<AtomicBool>,
    worker: Option<std::thread::JoinHandle<Result<()>>>,
}
impl HostedResourceServer {
    pub fn start(server: ResourceServer) -> Self {
        Self {
            stopping: server.stopping.clone(),
            worker: Some(std::thread::spawn(move || server.serve())),
        }
    }
}
impl Drop for HostedResourceServer {
    fn drop(&mut self) {
        self.stopping.store(true, Ordering::Relaxed);
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}
pub fn normalize_locator(value: &str, root: &Path) -> String {
    let mut raw = value.trim().to_owned();
    if raw.is_empty() {
        raw = std::env::var("LINOPE_RESOURCE_STORE").unwrap_or_default();
    }
    if raw.is_empty() {
        raw = std::fs::read_to_string(root.join(".linope/config.json"))
            .ok()
            .and_then(|text| serde_json::from_str::<Value>(&text).ok())
            .and_then(|v| v["resource_store"].as_str().map(str::to_owned))
            .unwrap_or_default();
    }
    if raw.is_empty() {
        raw = "file:.linope/resources.json".into();
    }
    let scheme = raw.split_once(':').is_some_and(|(prefix, _)| {
        prefix.len() > 1
            && prefix
                .chars()
                .all(|ch| ch.is_ascii_alphanumeric() || "+._-".contains(ch))
    });
    if scheme { raw } else { format!("file:{raw}") }
}
fn local_path(locator: &str, root: &Path) -> Result<PathBuf> {
    let raw = locator.split_once(':').map_or(locator, |(_, p)| p);
    crate::environment::mount::from_base(root, Path::new(raw.strip_prefix("//").unwrap_or(raw)))
}
impl ResourceServer {
    pub fn bind(root: &Path, locator: &str, host: &str, port: u16) -> Result<Self> {
        if !["127.0.0.1", "localhost", "::1"].contains(&host) {
            return Err(KernelError::value(
                "The resource service can only listen on the loopback address",
            ));
        }
        let locator = normalize_locator(locator, root);
        if !locator.starts_with("file:") && !locator.starts_with("local:") {
            return Err(KernelError::value(
                "The resource service only reads the local ledger",
            ));
        }
        let path = local_path(&locator, root)?;
        let state_path = path.with_file_name("http-server.json");
        if let Ok(state) = crate::resource::memory::backends::read_json(&state_path)
            && state["resource_store"] == locator
            && let Some(port) = state["port"].as_u64()
            && TcpStream::connect_timeout(
                &format!("127.0.0.1:{port}").parse().unwrap(),
                Duration::from_millis(200),
            )
            .is_ok()
        {
            return Err(KernelError::runtime("resource server already running"));
        }
        let address = if host == "::1" {
            format!("[::1]:{port}")
        } else {
            format!("{host}:{port}")
        };
        let server = tiny_http::Server::http(address)
            .map_err(|e| KernelError::new("OSError", e.to_string()))?;
        let port = server.server_addr().to_ip().unwrap().port();
        let node_base = std::fs::read_to_string(root.join(".linope/config.json"))
            .ok()
            .and_then(|text| serde_json::from_str::<Value>(&text).ok())
            .and_then(|value| value["node_base"].as_str().map(str::to_owned))
            .filter(|value| value.starts_with("http://") || value.starts_with("https://"))
            .unwrap_or_else(|| format!("http://127.0.0.1:{port}"));
        crate::resource::memory::backends::replace_json(
            &state_path,
            &json!({"host":host,"port":port,"pid":std::process::id(),"resource_store":locator,"node_base":node_base}),
        )?;
        Ok(Self {
            server,
            access: Default::default(),
            host: host.into(),
            port,
            locator,
            node_base,
            workspace: root.to_path_buf(),
            path,
            state_path,
            stopping: Arc::new(AtomicBool::new(false)),
        })
    }
    pub fn serve(&self) -> Result<()> {
        while !self.stopping.load(Ordering::Relaxed) {
            if let Some(request) = self.server.recv_timeout(Duration::from_millis(50))? {
                let session = request
                    .headers()
                    .iter()
                    .find(|header| header.field.equiv("X-Linope-Session"))
                    .map(|header| header.value.as_str().to_string())
                    .unwrap_or_default();
                let (code, body, mime) = self
                    .respond(
                        request.method().as_str(),
                        request.url(),
                        request.headers().iter().any(|h| {
                            h.field.equiv("Accept") && h.value.as_str().contains("application/json")
                        }),
                        &session,
                    )
                    .unwrap_or_else(|error| {
                        (
                            400,
                            serde_json::to_vec(&json!({"error":error.message})).unwrap(),
                            "application/json; charset=utf-8",
                        )
                    });
                let response = tiny_http::Response::from_data(body)
                    .with_status_code(tiny_http::StatusCode(code))
                    .with_header(tiny_http::Header::from_bytes("Content-Type", mime).unwrap());
                let _ = request.respond(response);
            }
        }
        Ok(())
    }
    pub fn respond(
        &self,
        method: &str,
        target: &str,
        accept_json: bool,
        session: &str,
    ) -> Result<(u16, Vec<u8>, &'static str)> {
        if target.starts_with("/context/") {
            return self.context_view(method, target, session);
        }
        if target.contains(['?', '#']) {
            return Ok((
                400,
                serde_json::to_vec(&json!({"error":"query not allowed"}))?,
                "application/json; charset=utf-8",
            ));
        }
        let base = if self.host == "::1" {
            format!("http://[::1]:{}", self.port)
        } else {
            format!("http://127.0.0.1:{}", self.port)
        };
        let full = format!("{base}{target}");
        let action = if method == "POST" {
            Some(uri::parse_action_uri(&full)?)
        } else {
            None
        };
        let content = target.ends_with("/content");
        let handle = if let Some((handle, _)) = &action {
            handle.clone()
        } else if content {
            uri::parse_content_uri(&full)?
        } else {
            uri::parse_resource_uri(&full)?
        };
        let mut ledger = crate::resource::memory::backends::read_json(&self.path)?;
        let pages = ledger
            .pointer("/sections/resource/pages")
            .and_then(Value::as_object);
        let found = pages
            .and_then(|pages| {
                pages
                    .iter()
                    .find(|(_, row)| row["link"]["handle"] == handle && valid_page(row))
            })
            .map(|(key, row)| (key.clone(), row.clone()));
        let json_body = |code, value: Value| {
            Ok((
                code,
                serde_json::to_vec(&value)?,
                "application/json; charset=utf-8",
            ))
        };
        let Some((key, row)) = found else {
            return json_body(404, json!({"error":"resource not found"}));
        };
        // Standalone ledgers have no process stamp. A stamped page additionally
        // requires a live session and the corresponding active file lease.
        let address = row["page"]["address"].as_str().unwrap_or("");
        let mut private_path = None;
        let owner = [&row, &row["page"], &row["link"]].into_iter().find(|v| {
            v.get("instance_id").is_some() || v.get("pid").is_some() || v.get("lease_id").is_some()
        });
        if let Some(owner) = owner {
            let Some(identity) = self.session(session) else {
                return json_body(401, json!({"error":"session required"}));
            };
            let access = self.access.read().expect("resource access");
            let permitted = access.records.iter().any(|p| {
                !p.historical
                    && p.status == crate::process::resource_record::RecordStatus::Ready
                    && identity["epoch"] == p.kernel_epoch
                    && owner["instance_id"] == p.instance_id
                    && (identity["role"] == "admin"
                        || (identity["instance_id"] == p.instance_id && identity["pid"] == p.pid))
                    && p.leases.iter().any(|lease| {
                        lease.kind == "file"
                            && lease.handle == handle
                            && lease.instance_id == p.instance_id
                            && lease.generation == p.generation
                            && lease.operations.iter().any(|op| op == "read")
                            && row["link"]["resource_id"] == lease.resource_id
                            && {
                                private_path = self.authorized_file(lease, address);
                                private_path.is_some()
                            }
                    })
            });
            if !permitted {
                return json_body(403, json!({"error":"Invalid resource lease"}));
            }
        }
        let state = row["page"]["state"].as_str().unwrap_or("resident");
        let menu = file_resource_payload(address, &handle, state, &base)?;
        if let Some((_, action)) = action {
            if menu["_links"].get(&action).is_none() {
                return json_body(409, json!({"error":"relation not offered","rel":action}));
            }
            let state = match action.as_str() {
                "pin" => "pinned",
                "swap" => "swapped",
                _ => "resident",
            };
            ledger["sections"]["resource"]["pages"][&key]["page"]["state"] = json!(state);
            crate::resource::memory::backends::replace_json(&self.path, &ledger)?;
            return json_body(200, file_resource_payload(address, &handle, state, &base)?);
        }
        if method != "GET" {
            return json_body(405, json!({"error":"method not allowed"}));
        }
        if !content {
            return json_body(200, menu);
        }
        if menu["_links"].get("content").is_none() {
            return json_body(409, json!({"error":"relation not offered"}));
        }
        let sidecar = PathBuf::from(format!("{address}.summary"));
        let body_path = if let Some(path) = private_path {
            path
        } else if state == "pinned" && sidecar.is_file() {
            sidecar
        } else {
            PathBuf::from(address)
        };
        let text = match std::fs::read_to_string(body_path) {
            Ok(text) => text,
            Err(error) => return json_body(404, json!({"error":error.to_string()})),
        };
        if accept_json {
            let mut menu = menu;
            menu["content"] = json!(text);
            json_body(200, menu)
        } else {
            Ok((200, text.into_bytes(), "text/plain; charset=utf-8"))
        }
    }

    fn authorized_file(
        &self,
        lease: &crate::process::resource_record::HeldResource,
        address: &str,
    ) -> Option<PathBuf> {
        use crate::environment::{
            file_io::FileDoor,
            filesystem::FilesystemView,
            mount::{from_base, inside},
        };
        let root = from_base(
            &self.workspace,
            Path::new(lease.identity.get("root")?.as_str()?),
        )
        .ok()?;
        let view = FilesystemView::local(&root, "read-only")
            .ok()?
            .restricted(&lease.constraints);
        let file = FileDoor { filesystem: &view }
            .open_managed(address, false, Some(&root), &self.workspace)
            .ok()?;
        if !inside(&root, &file) {
            return None;
        }
        for key in ["roots", "paths"] {
            if let Some(allowed) = lease.constraints.get(key)
                && !allowed
                    .as_array()?
                    .iter()
                    .filter_map(Value::as_str)
                    .any(|raw| {
                        from_base(&self.workspace, Path::new(raw)).is_ok_and(|p| {
                            if key == "roots" {
                                inside(&p, &file)
                            } else {
                                p == file
                            }
                        })
                    })
            {
                return None;
            }
        }
        Some(file)
    }
    fn session(&self, id: &str) -> Option<Value> {
        self.access.read().ok()?.sessions.get(id).cloned()
    }
    fn context_view(
        &self,
        method: &str,
        target: &str,
        session: &str,
    ) -> Result<(u16, Vec<u8>, &'static str)> {
        if method != "GET" {
            return json_body(405, json!({"error":"context records are read with GET"}));
        }
        let root = self.workspace.join(".linope/file_system");
        let Some(identity) = self.session(session) else {
            return json_body(401, json!({"error":"session required"}));
        };
        let id = target.trim_start_matches("/context/").trim_matches('/');
        if id.is_empty() || id.contains('/') || id.contains("..") {
            return json_body(404, json!({"error":"record not found"}));
        }
        let Some(path) = find_record(&root.join("records"), id) else {
            return json_body(404, json!({"error":"record not found"}));
        };
        let mut record: Value = serde_json::from_str(&std::fs::read_to_string(path)?)
            .map_err(|error| KernelError::value(error.to_string()))?;
        let capability = record["producer"]["capability"].as_str().unwrap_or("");
        let owner = record["producer"]["instance_id"].as_str().unwrap_or("");
        let role = identity["role"].as_str().unwrap_or("");
        let instance = identity["instance_id"].as_str().unwrap_or("");
        if role != "admin"
            && (instance.is_empty()
                || instance != owner
                || identity["pid"] != record["producer"]["pid"]
                || identity["epoch"] != record["message"]["kernel_epoch"])
        {
            return json_body(403, json!({"error":"The context is not authorized"}));
        }
        if !capability.is_empty()
            && self
                .access
                .read()
                .expect("resource access")
                .disabled
                .contains_key(capability)
            && let Some(message) = record.get_mut("message")
        {
            message["result"] = json!({"isolated": true, "message": "结果已隔离"});
            message["params"] = Value::Null;
        }
        record["href"] = json!(format!(
            "{}/context/{id}",
            self.node_base.trim_end_matches('/')
        ));
        json_body(200, record)
    }
}

fn json_body(code: u16, value: Value) -> Result<(u16, Vec<u8>, &'static str)> {
    Ok((
        code,
        serde_json::to_vec(&value)?,
        "application/json; charset=utf-8",
    ))
}

fn find_record(dir: &Path, id: &str) -> Option<PathBuf> {
    if !dir.is_dir() {
        return None;
    }
    let direct = dir.join(format!("{id}.json"));
    if direct.is_file() {
        return Some(direct);
    }
    for entry in std::fs::read_dir(dir).ok()? {
        let path = entry.ok()?.path();
        if path.is_dir() {
            if let Some(found) = find_record(&path, id) {
                return Some(found);
            }
        } else if path.file_stem().and_then(|name| name.to_str()) == Some(id)
            && path.extension().is_some_and(|ext| ext == "json")
        {
            return Some(path);
        }
    }
    None
}
fn valid_page(row: &Value) -> bool {
    row["page"]["address"]
        .as_str()
        .is_some_and(|s| !s.is_empty())
        && row["link"]["relation"]
            .as_str()
            .is_some_and(|s| !s.is_empty())
        && row["link"]["resource_id"]
            .as_str()
            .is_some_and(|s| !s.is_empty())
        && ["resident", "pinned", "swapped"]
            .contains(&row["page"]["state"].as_str().unwrap_or("resident"))
        && row["page"]
            .get("size")
            .is_none_or(|size| size.as_u64().is_some())
}
impl Drop for ResourceServer {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.state_path);
    }
}
