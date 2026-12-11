//! Standalone owner of resource and scheduler state; no capability transport is attached.
use crate::{
    KernelError, Object, Result,
    command::{
        events::{EventSink, KernelEvent},
        parser,
    },
    process::{
        process_manager::CapabilityProcess,
        resource_record::{ProcessResourceBook, RecordStatus},
    },
    resource::pool::ResourcePool,
    scheduler::{
        access,
        model_core::{
            cores::Cores,
            model::{DisconnectedModelDriver, ModelDriver},
        },
        turn::drive::Drive,
    },
    thread::ThreadTable,
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::PathBuf,
    sync::{Arc, Mutex},
};
struct Sequenced {
    sink: Arc<dyn EventSink>,
    sequence: Mutex<u64>,
}
impl EventSink for Sequenced {
    fn emit(&self, mut event: KernelEvent) {
        let mut sequence = self.sequence.lock().unwrap();
        *sequence += 1;
        event.seq = *sequence;
        self.sink.emit(event);
    }
}
pub struct KernelRuntime {
    pub root: PathBuf,
    pub cwd: PathBuf,
    pub pool: ResourcePool,
    pub book: ProcessResourceBook,
    pub processes: BTreeMap<i64, Arc<Mutex<CapabilityProcess>>>,
    pub tasks: BTreeMap<i64, Arc<Mutex<ThreadTable>>>,
    pub drive: Drive,
    pub sink: Arc<dyn EventSink>,
    pub env_file: String,
    pub once: BTreeSet<i64>,
    pub background_services: bool,
    pub resource_servers: Vec<crate::hypermedia::http_server::HostedResourceServer>,
    closed: bool,
}
impl KernelRuntime {
    pub fn new(root: PathBuf, cwd: PathBuf, sink: Arc<dyn EventSink>) -> Result<Self> {
        let driver = Arc::new(DisconnectedModelDriver);
        Self::with_driver(root, cwd, sink, driver)
    }
    pub fn with_driver(
        root: PathBuf,
        cwd: PathBuf,
        sink: Arc<dyn EventSink>,
        driver: Arc<dyn ModelDriver>,
    ) -> Result<Self> {
        let sink: Arc<dyn EventSink> = Arc::new(Sequenced {
            sink,
            sequence: Mutex::new(0),
        });
        let mut book = ProcessResourceBook::new(Some(cwd.join(".linope/processes.json")))?;
        crate::process::process_manager::liveness::reap_dead(&mut book)?;
        let pool = ResourcePool::configured(&cwd)?;
        let cores = Arc::new(Cores::new(1, driver)?);
        let drive = Drive::new(cores, sink.clone());
        Ok(Self {
            root,
            cwd,
            pool,
            book,
            processes: BTreeMap::new(),
            tasks: BTreeMap::new(),
            drive,
            sink,
            env_file: String::new(),
            once: BTreeSet::new(),
            background_services: false,
            resource_servers: Vec::new(),
            closed: false,
        })
    }
    pub fn emit(&self, kind: &str, data: Value, pid: Option<i64>, turn_id: &str) {
        let mut event = KernelEvent::new(kind, data.as_object().cloned().unwrap_or_default());
        event.pid = pid;
        event.turn_id = turn_id.into();
        self.sink.emit(event);
    }
    pub fn execute(&mut self, text: &str) -> Result<Value> {
        let mut argv = if text.trim_start().starts_with("create ") {
            parser::tokenize(text)?
        } else {
            parser::split_line(text)?
        };
        if argv.starts_with(&["model".into(), "run".into()])
            && let Some(position) = argv.iter().position(|word| word == "--")
            && let Some(body) = argv.get_mut(position + 1)
            && body.starts_with(['\'', '"'])
        {
            let parts = parser::tokenize(body)?;
            if parts.len() == 1 {
                *body = parts[0].clone();
            }
        }
        crate::command::dispatch::run(self, &argv)
    }
    pub fn step(&mut self) {
        for completion in self.drive.step() {
            if self.alive(completion.pid)
                && !self
                    .drive
                    .turns
                    .values()
                    .any(|turn| turn.pid == completion.pid)
            {
                let _ = self.note(completion.pid, "sleeping", "", "");
            }
            match completion.result {
                Ok(value) => self.journal(
                    json!({"kind":"model","pid":completion.pid,"text":output_text(&value)}),
                ),
                Err(error) => {
                    self.journal(json!({"kind":"model","pid":completion.pid,"error":error.message}))
                }
            }
            if self.once.contains(&completion.pid) {
                let _ = self.stop(completion.pid);
            }
        }
        self.flush_resource_events();
    }
    pub fn journal(&self, row: Value) {
        let _ = crate::trace::journal::Journal::new(crate::trace::journal::journal_beside(
            self.book.ledger.as_ref().unwrap(),
        ))
        .append(row.as_object().cloned().unwrap_or_default());
    }
    fn flush_resource_events(&mut self) {
        for mut fact in self.pool.take_events() {
            let pid = fact["pid"].as_i64();
            let kind = fact
                .as_object_mut()
                .unwrap()
                .remove("event")
                .and_then(|v| v.as_str().map(str::to_owned))
                .unwrap_or("resource.changed".into());
            self.emit(&kind, fact, pid, "");
        }
    }
    pub fn start(
        &mut self,
        _name: &str,
        _changes: &[(String, String)],
        _chosen: &[String],
        _options: crate::process::reconcile::StartOptions<'_>,
        _once: bool,
    ) -> Result<i64> {
        Err(KernelError::new("CapabilityNotConnected", "能力未连接"))
    }
    pub fn alive(&self, pid: i64) -> bool {
        self.processes
            .get(&pid)
            .is_some_and(|process| process.lock().unwrap().is_alive())
    }
    pub fn choose(&self, text: &str) -> Result<i64> {
        let pid = text.parse::<i64>().ok();
        if let Some(pid) = pid
            && self.alive(pid)
        {
            return Ok(pid);
        }
        let live = self
            .processes
            .keys()
            .filter(|pid| self.alive(**pid))
            .map(i64::to_string)
            .collect::<Vec<_>>();
        Err(parser::usage(format!(
            "Write the full pid. Still alive: {}",
            if live.is_empty() {
                "none".into()
            } else {
                live.join(", ")
            }
        )))
    }
    pub fn grants(&self, pid: i64) -> Vec<crate::resource::definition::ResourceGrant> {
        self.processes
            .get(&pid)
            .map(|process| process.lock().unwrap().activation.grants.clone())
            .or_else(|| self.book.records.get(&pid).map(|record| record.grants()))
            .unwrap_or_default()
    }
    pub fn remember(
        &mut self,
        pid: i64,
        kind: &str,
        text: &str,
        state: &str,
    ) -> Result<Option<String>> {
        {
            let grants = self.grants(pid);
            access::remember(&mut self.pool, &grants, kind, text, state)
        }
    }
    pub fn note(&self, pid: i64, activity: &str, peer: &str, way: &str) -> Result<()> {
        crate::trace::activity::ActivityLog {
            path: self
                .book
                .ledger
                .as_ref()
                .unwrap()
                .with_file_name("activity.jsonl"),
        }
        .append(pid, activity, peer, way)
    }
    pub fn activity(&self, pid: i64) -> Result<Option<Object>> {
        crate::trace::activity::ActivityLog {
            path: self
                .book
                .ledger
                .as_ref()
                .unwrap()
                .with_file_name("activity.jsonl"),
        }
        .latest(pid)
    }
    pub fn stop(&mut self, pid: i64) -> Result<()> {
        if self
            .book
            .records
            .get(&pid)
            .is_some_and(|record| record.status == RecordStatus::Closed)
        {
            return Ok(());
        }
        if let Some(process) = self.processes.get(&pid) {
            let name = process
                .lock()
                .unwrap()
                .activation
                .definition
                .instance_id
                .clone();
            let stopped = process.lock().unwrap().stop();
            let released = self.pool.release(pid);
            let saved = self.book.close(pid);
            self.tasks.remove(&pid);
            self.note(pid, "closed", "", "")?;
            self.emit("process.closed", json!({"capability":name}), Some(pid), "");
            self.flush_resource_events();
            stopped?;
            released?;
            saved?;
        }
        Ok(())
    }
    pub fn close(&mut self) {
        if self.closed {
            return;
        }
        self.closed = true;
        for pid in self.processes.keys().copied().collect::<Vec<_>>() {
            let _ = self.stop(pid);
        }
        self.resource_servers.clear();
    }
    pub fn ask(&mut self, _pid: i64, _message: Value) -> Result<Value> {
        Err(KernelError::new("CapabilityNotConnected", "能力未连接"))
    }
    pub fn ping(&mut self, _pid: i64) -> Result<Value> {
        Err(crate::process::reconcile::disconnected())
    }
    pub fn show(&mut self, pid: i64, selector: &str) -> Result<Value> {
        let record = self
            .book
            .records
            .get(&pid)
            .cloned()
            .ok_or_else(|| parser::usage(format!("No such process: {pid}")))?;
        let activity = self.activity(pid)?.unwrap_or_default();
        let state = if record.status == RecordStatus::Closed {
            "closed"
        } else {
            activity
                .get("activity")
                .and_then(Value::as_str)
                .unwrap_or("sleeping")
        };
        let counterpart = activity.get("with").and_then(Value::as_str).unwrap_or("");
        let way = activity.get("way").and_then(Value::as_str).unwrap_or("");
        let memory_id = record
            .leases
            .iter()
            .find(|l| l.kind == "memory")
            .map(|l| l.resource_id.as_str());
        let shares = self
            .book
            .records
            .values()
            .filter(|r| {
                r.pid != pid
                    && r.status != RecordStatus::Closed
                    && memory_id.is_some_and(|id| {
                        r.leases
                            .iter()
                            .any(|l| l.kind == "memory" && l.resource_id == id)
                    })
            })
            .map(|r| r.pid.to_string())
            .collect::<Vec<_>>();
        let mut document = crate::hypermedia::process_page::page_document(
            &crate::hypermedia::process_page::process_page(
                &record,
                state,
                counterpart,
                way,
                &shares,
            ),
        );
        let grants = self.grants(pid);
        if let Some(memory) = access::memory_contents(&mut self.pool, &grants, selector)? {
            document["memory"] = memory;
        }
        self.note_expired(pid)?;
        Ok(document)
    }
    pub fn list(&self) -> Result<Value> {
        let mut rows = Vec::new();
        for record in self.book.records.values() {
            let activity = self.activity(record.pid)?.unwrap_or_default();
            rows.push(json!({"pid":record.pid,"capability":record.capability_id,"activity":if record.status==RecordStatus::Closed{"closed"}else{activity.get("activity").and_then(Value::as_str).unwrap_or("sleeping")},"status":record.status}));
        }
        Ok(json!(rows))
    }
    pub fn note_expired(&mut self, pid: i64) -> Result<()> {
        let grants = self.grants(pid);
        let expired = access::take_expired_sections(&mut self.pool, &grants)?;
        if !expired.is_empty() {
            self.emit("memory.expired",json!({"files":expired.iter().map(|p|json!({"name":p.name,"until":p.until})).collect::<Vec<_>>()}),Some(pid),"");
        }
        Ok(())
    }
    pub fn load(
        &mut self,
        _pid: i64,
        _kind: &str,
        _body: Value,
        _selector: &str,
        _with_model: bool,
    ) -> Result<Value> {
        Err(crate::process::reconcile::disconnected())
    }
}
impl Drop for KernelRuntime {
    fn drop(&mut self) {
        self.close();
    }
}
pub fn output_text(value: &Value) -> String {
    value
        .as_str()
        .map(str::to_owned)
        .unwrap_or_else(|| access::python_spaced_json(value))
}
