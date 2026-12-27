//! One runtime per workspace. It owns every process, grant, pending reply and model worker.
use crate::process::instance::Instance;
use crate::services::groups::Groups;
use crate::{
    KernelError, Result,
    communication::{broker::Broker, identity::Identity, session::SessionTable},
    environment::{file_io::is_kernel_control, filesystem::FilesystemView, mount},
    file_system::{
        context::SealedContext, git_store::GitStore, index::ContextIndex, mailbox,
        message::PROTOCOL,
    },
    process::resource_record::{ProcessResourceBook, RecordStatus},
    resource::{
        lease::random_hex,
        policy::{PolicyStore, RangePolicy},
        pool::ResourcePool,
    },
    scheduler::model_core::{cores::Cores, provider::IpcModelDriver},
    thread::ThreadTable,
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::File,
    path::{Path, PathBuf},
    sync::Arc,
    time::Instant,
};
#[derive(Clone)]
pub(crate) struct Reply {
    pub(crate) caller: Identity,
    pub(crate) rpc: Option<Value>,
    pub(crate) id: String,
}
pub(crate) struct Startup {
    pub(crate) reply: Reply,
    pub(crate) dependencies: Vec<String>,
    pub(crate) ids: Vec<String>,
    pub(crate) model: bool,
    pub(crate) since: Instant,
}
pub(crate) struct ModelJob {
    pub(crate) answered: bool,
    pub(crate) reply: Reply,
    pub(crate) owner: Option<crate::trace::context::ExecutionContext>,
    pub(crate) target: String,
    pub(crate) posted: bool,
}
#[derive(Default)]
pub(crate) struct LaunchData {
    pub(crate) scheduling: crate::load_balancing::hints::Scheduling,
    pub(crate) rtt_ms: u64,
    pub(crate) grant_count: usize,
    pub(crate) request_id: String,
    pub(crate) changes: Vec<(String, String)>,
    pub(crate) tools: BTreeMap<String, super::invocation::routing::ToolBinding>,
    pub(crate) card: Option<Value>,
    pub(crate) once: bool,
    pub(crate) expires: Option<Instant>,
}
pub struct KernelRuntime {
    pub epoch: String,
    pub workspace: PathBuf,
    pub install: PathBuf,
    pub endpoint: String,
    pub admin_token: String,
    pub pool: ResourcePool,
    pub book: ProcessResourceBook,
    pub policies: PolicyStore,
    pub broker: Broker,
    pub sessions: SessionTable,
    pub instances: BTreeMap<String, Instance>,
    pub credentials: BTreeMap<String, Identity>,
    pub tasks: BTreeMap<i64, ThreadTable>,
    pub index: ContextIndex,
    pub git: GitStore,
    pub fs_root: PathBuf,
    pub lives: BTreeMap<(String, String), SealedContext>,
    pub archive_jobs: Vec<SealedContext>,
    pub(crate) drive: crate::scheduler::turn::drive::Drive,
    pub(crate) snapshots: BTreeMap<String, (String, String, Value)>,
    pub(crate) deadlines: BTreeMap<String, Instant>,
    pub(crate) pending: std::collections::VecDeque<super::invocation::routing::Pending>,
    pub(crate) managed: BTreeMap<String, Instant>,
    pub(crate) questions_by_turn: BTreeMap<String, String>,
    pub defer_reply: bool,
    pub(crate) pids: crate::process::pid::PidAllocator,
    pub terminals: BTreeMap<String, String>,
    pub secrets: BTreeMap<String, String>,
    pub files: FilesystemView,
    pub lock: Option<File>,
    pub(crate) cores: Arc<Cores>,
    pub(crate) driver: Arc<IpcModelDriver>,
    pub(crate) provider: String,
    pub(crate) services: BTreeSet<String>,
    pub(crate) config: BTreeMap<String, LaunchData>,
    pub(crate) reviews: super::jobs::Reviews,
    pub(crate) groups: Groups,
    pub(crate) resource_server: Option<crate::hypermedia::http_server::HostedResourceServer>,
    pub(crate) startups: Vec<Startup>,
    pub(crate) models: BTreeMap<String, ModelJob>,
    pub(crate) continuations: BTreeMap<String, super::invocation::continuation::Turn>,
    pub(crate) commands: BTreeMap<String, (Reply, i64, Option<i64>)>,
    pub(crate) roots: BTreeMap<String, String>,
    pub(crate) seen: BTreeSet<String>,
    pub(crate) tool_instances: BTreeMap<String, String>,
    pub(crate) environment: String,
    pub(crate) credential_files: Vec<PathBuf>,
    pub children: BTreeMap<String, std::process::Child>,
    pub(crate) stopping: bool,
    pub(crate) plugins: crate::runtime::lp::PluginIndex,
    pub(crate) clocks: BTreeMap<String, RequestClock>,
    pub(crate) diagnostics: Option<std::sync::Arc<crate::trace::journal::DiagnosticLog>>,
    pub(crate) plugin_io: BTreeMap<String, crate::runtime::process::capture::PluginCapture>,
    pub(crate) stderr_tails: BTreeMap<String, Vec<u8>>,
    pub(crate) event_sink: std::sync::Arc<dyn crate::communication::events::EventSink>,
}
#[derive(Clone)]
pub(crate) struct RequestClock {
    pub accepted: Instant,
    pub queued: Option<Instant>,
    pub dispatched: Option<Instant>,
    pub started_at: String,
    pub dispatched_at: Option<String>,
    pub input_record_id: Option<String>,
    pub output_record_id: Option<String>,
    pub reused: bool,
    pub user_wait_ended: bool,
}
impl KernelRuntime {
    pub fn open(workspace: PathBuf, install: PathBuf) -> Result<Self> {
        std::fs::create_dir_all(workspace.join(".linope"))?;
        let lock = acquire_lock(&workspace)?;
        let epoch = random_hex(16);
        let admin_token = random_hex(24);
        let fs_root = mailbox::root_for(&workspace);
        std::fs::create_dir_all(mailbox::ingress_dir(&fs_root, &epoch))?;
        let endpoint = fs_root.display().to_string();
        let mut book = ProcessResourceBook::new(Some(workspace.join(".linope/processes.json")))?;
        for record in book.records.values_mut() {
            if record.kernel_epoch != epoch {
                record.historical = true;
                record.status = RecordStatus::Closed;
            }
        }
        book.save()?;
        let policies = load_policy(&workspace)?;
        let index = ContextIndex::open(&fs_root)?;
        let git = GitStore::open(&fs_root)?;
        let driver = Arc::new(IpcModelDriver::disconnected());
        driver.connect_mailbox(fs_root.clone(), &epoch);
        let cores = Arc::new(Cores::new(1, driver.clone())?);
        let diagnostics = crate::trace::journal::DiagnosticLog::open(&fs_root, &epoch).ok();
        let event_sink: Arc<dyn crate::communication::events::EventSink> = diagnostics
            .as_ref()
            .map(|log| Arc::new(log.sink()) as Arc<dyn crate::communication::events::EventSink>)
            .unwrap_or_else(|| Arc::new(crate::communication::events::NullEventSink));
        let mut kernel = Self {
            drive: crate::scheduler::turn::drive::Drive::new(cores.clone(), event_sink.clone()),
            cores,
            driver,
            provider: String::new(),
            services: BTreeSet::new(),
            config: BTreeMap::new(),
            reviews: Default::default(),
            groups: Groups::default(),
            resource_server: None,
            startups: Vec::new(),
            models: BTreeMap::new(),
            continuations: BTreeMap::new(),
            commands: BTreeMap::new(),
            roots: BTreeMap::new(),
            seen: BTreeSet::new(),
            tool_instances: BTreeMap::new(),
            environment: String::new(),
            credential_files: Vec::new(),
            children: BTreeMap::new(),
            plugins: crate::runtime::lp::PluginIndex::scan(&install)?,
            epoch,
            workspace: workspace.clone(),
            install,
            endpoint,
            admin_token,
            pool: ResourcePool::configured(&workspace)?,
            book,
            policies,
            broker: Broker::default(),
            sessions: SessionTable::default(),
            instances: BTreeMap::new(),
            credentials: BTreeMap::new(),
            tasks: BTreeMap::new(),
            index,
            git,
            fs_root,
            lives: BTreeMap::new(),
            archive_jobs: Vec::new(),
            snapshots: Default::default(),
            deadlines: Default::default(),
            pending: Default::default(),
            managed: Default::default(),
            questions_by_turn: Default::default(),
            defer_reply: false,
            pids: Default::default(),
            terminals: BTreeMap::new(),
            secrets: BTreeMap::new(),
            files: FilesystemView::local(&workspace, "workspace-write")?,
            lock: Some(lock),
            stopping: false,
            clocks: BTreeMap::new(),
            diagnostics,
            plugin_io: BTreeMap::new(),
            stderr_tails: BTreeMap::new(),
            event_sink,
        };
        kernel.recover_archives()?;
        std::fs::write(workspace.join(".linope/admin.token"), &kernel.admin_token)?;
        let info = json!({"transport":"file_system","epoch":kernel.epoch,"root":kernel.fs_root,"pid":std::process::id(),"protocol":PROTOCOL});
        let pending = workspace.join(".linope/kernel.json.tmp");
        std::fs::write(&pending, info.to_string())?;
        std::fs::rename(pending, workspace.join(".linope/kernel.json"))?;
        Ok(kernel)
    }
    pub(crate) fn running(&self) -> Value {
        let active: std::collections::HashMap<_, _> = self
            .broker
            .inflight
            .values()
            .filter(|call| call.caller.pid == 0)
            .map(|call| (&call.parent_request_id, &call.target.task_id))
            .collect();
        let mut rows: Vec<_> = self
            .commands
            .values()
            .filter(|(reply, _, _)| reply.caller.role != "model_tool")
            .map(|(reply, pid, _)| {
                let task = self
                    .tasks
                    .get(pid)
                    .and_then(|table| table.get(active.get(&reply.id)?));
                json!({"request_id":reply.id,"pid":pid,
                    "text":self.questions_by_turn.get(&reply.id),
                    "task_id":task.map(|t| &t.id),
                    "instance_id":task.and_then(|t|t.execution.as_ref()).map(|e|&e.instance_id),
                    "state":task.map(|t|&t.state),"pc":task.map(|t|&t.program_counter)})
            })
            .collect();
        rows.extend(
            self.pending
                .iter()
                .filter_map(|p| p.running())
                .filter(|row| {
                    !self
                        .roots
                        .contains_key(row["request_id"].as_str().unwrap_or(""))
                }),
        );
        rows.extend(
            self.models
                .iter()
                .filter(|(_, job)| {
                    job.reply.caller.role == "admin"
                        && !job.answered
                        && !self.continuations.contains_key(&job.reply.id)
                })
                .map(|(id, job)| {
                    json!({"request_id":job.reply.id,"state":self.drive.book.state(id),
                    "instance_id":job.target,"pc":if job.posted {"using_model"} else {"ask_model"}})
                }),
        );
        json!(rows)
    }
    pub fn stopping(&self) -> bool {
        self.stopping
    }
    pub(crate) fn request_stop(&mut self) -> Result<Value> {
        self.stopping = true;
        Ok(json!({"stopping": true}))
    }
    pub(crate) fn administrator(&self) -> Identity {
        Identity {
            connection_id: String::new(),
            role: "admin".into(),
            instance_id: "kernel".into(),
            pid: 0,
            generation: 0,
            epoch: self.epoch.clone(),
        }
    }
    pub(crate) fn safe_path(&self, raw: &str) -> Result<PathBuf> {
        let path = mount::from_base(&self.workspace, Path::new(raw))?;
        if !mount::inside(&self.workspace, &path)
            || is_kernel_control(&path, &self.workspace)
            || path
                .components()
                .any(|p| p.as_os_str().eq_ignore_ascii_case(".git"))
        {
            return Err(KernelError::permission(
                "Path outside the permitted workspace",
            ));
        }
        Ok(path)
    }
}

fn load_policy(workspace: &Path) -> Result<PolicyStore> {
    let path = workspace.join(".linope/sandbox.json");
    let cfg: Value = if path.is_file() {
        serde_json::from_slice(&std::fs::read(path)?)?
    } else {
        json!({})
    };
    let explicit = cfg
        .get("ceiling")
        .or_else(|| cfg.get("resources").map(|_| &cfg));
    let ceiling: RangePolicy = match explicit {
        Some(raw) => serde_json::from_value(raw.clone())?,
        None => PolicyStore::workspace_ceiling(&workspace.to_string_lossy()),
    };
    let mut store = PolicyStore::new(ceiling);
    if let Some(provider) = cfg.get("provider").filter(|v| !v.is_null()) {
        store.provider = Some(serde_json::from_value(provider.clone())?);
        store.mode = cfg
            .get("mode")
            .map(|v| serde_json::from_value(v.clone()))
            .transpose()?;
    } else if explicit.is_some() {
        store.independent = Some(store.ceiling.clone());
    }
    Ok(store)
}
fn acquire_lock(workspace: &Path) -> Result<File> {
    let path = workspace.join(".linope/kernel.lock");
    let mut file = std::fs::OpenOptions::new()
        .create(true)
        .truncate(false)
        .write(true)
        .open(&path)?;
    file.try_lock()
        .map_err(|_| KernelError::runtime("This workspace already has a kernel"))?;
    file.set_len(0)?;
    let identity =
        crate::process::process_manager::liveness::process_identity(std::process::id() as i64);
    use std::io::Write;
    writeln!(file, "pid={}", std::process::id())?;
    writeln!(file, "identity={identity}")?;
    Ok(file)
}

impl Drop for KernelRuntime {
    fn drop(&mut self) {
        if let Some(log) = &self.diagnostics {
            log.record(
                "info",
                "kernel",
                "kernel.stopped",
                serde_json::json!({"epoch": self.epoch})
                    .as_object()
                    .unwrap()
                    .clone(),
            );
            let _ = log.flush();
        }
        for child in self.children.values_mut() {
            let _ = child.kill();
            let _ = child.wait();
        }
        let _ = std::fs::remove_file(self.workspace.join(".linope/kernel.json"));
        let _ = std::fs::remove_file(self.workspace.join(".linope/admin.token"));
        self.lock.take();
    }
}

pub(crate) fn output_text(value: &Value) -> String {
    value
        .as_str()
        .map(str::to_owned)
        .unwrap_or_else(|| crate::scheduler::access::python_spaced_json(value))
}
pub(crate) fn rid() -> String {
    format!("req_{}", random_hex(12))
}
