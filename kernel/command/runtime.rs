//! One owner of process/resource state; pipe readers only deliver framed facts.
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
        model_core::{cores::Cores, model::ModelDriver, provider::ProviderDriver},
        turn::drive::Drive,
    },
    thread::ThreadTable,
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::{Path, PathBuf},
    sync::{Arc, Mutex},
    time::Duration,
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
    pub request_id: String,
    pub peer: Option<(i64, String)>,
    pub background_services: bool,
    pub resource_servers: Vec<crate::hypermedia::http_server::HostedResourceServer>,
    request_seq: u64,
    ping_seq: u64,
    closed: bool,
}
impl KernelRuntime {
    pub fn new(root: PathBuf, cwd: PathBuf, sink: Arc<dyn EventSink>) -> Result<Self> {
        let driver = Arc::new(ProviderDriver { root: root.clone() });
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
            request_id: String::new(),
            peer: None,
            background_services: false,
            resource_servers: Vec::new(),
            request_seq: 0,
            ping_seq: 0,
            closed: false,
        })
    }
    pub fn emit(&self, kind: &str, data: Value, pid: Option<i64>, turn_id: &str) {
        let mut event = KernelEvent::new(kind, data.as_object().cloned().unwrap_or_default());
        event.request_id = self.request_id.clone();
        event.pid = pid;
        event.turn_id = turn_id.into();
        self.sink.emit(event);
    }
    pub fn command(&mut self, text: &str, id: &str) -> bool {
        let text = text.trim();
        if text.is_empty() {
            return false;
        }
        self.request_seq += 1;
        self.request_id = if id.is_empty() {
            format!("request-{}", self.request_seq)
        } else {
            id.into()
        };
        let _ = crate::trace::journal::Journal::new(crate::trace::journal::journal_beside(
            self.book.ledger.as_ref().unwrap(),
        ))
        .append(
            json!({"kind":"line","text":text})
                .as_object()
                .unwrap()
                .clone(),
        );
        if ["exit", "quit"].contains(&text) {
            self.request_id.clear();
            return true;
        }
        match self.execute(text) {
            Ok(value) => self.emit(
                "command.completed",
                json!({"command":text,"value":value}),
                None,
                "",
            ),
            Err(error) => self.emit(
                "command.failed",
                json!({"command":text,"error":{"code":error.code,"message":error.message}}),
                None,
                "",
            ),
        };
        self.request_id.clear();
        false
    }
    pub fn execute(&mut self, text: &str) -> Result<Value> {
        if let Some((pid, _)) = &self.peer {
            self.journal(json!({"kind":"line","pid":pid,"text":text}));
        }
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
        name: &str,
        changes: &[(String, String)],
        chosen: &[String],
        options: crate::process::reconcile::StartOptions<'_>,
        once: bool,
    ) -> Result<i64> {
        let (mut declaration, definition) =
            crate::process::profile::load_declaration(&self.root, name, changes)?;
        declaration.append_chosen(chosen, &self.pool.registry)?;
        declaration.stamp_memory_space(changes)?;
        declaration.stamp_memory_scope(changes)?;
        let process = crate::process::reconcile::start(
            &mut self.pool,
            &mut self.book,
            &declaration,
            definition,
            options,
        )?;
        let pid = process.pid();
        self.tasks.insert(
            pid,
            Arc::new(Mutex::new(ThreadTable::with_sink(pid, self.sink.clone()))),
        );
        self.processes.insert(pid, Arc::new(Mutex::new(process)));
        self.flush_resource_events();
        if once {
            self.once.insert(pid);
        }
        self.note(pid, "sleeping", "", "")?;
        self.emit("process.started", json!({"capability":name}), Some(pid), "");
        Ok(pid)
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
    pub fn ask(&mut self, pid: i64, mut message: Value) -> Result<Value> {
        let process = self
            .processes
            .get(&pid)
            .cloned()
            .ok_or_else(|| parser::usage(format!("No such process: {pid}")))?;
        let thread = message["thread"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or(&pid.to_string())
            .to_owned();
        message["thread"] = json!(thread);
        let begin = {
            let mut process = process.lock().unwrap();
            if !process.is_alive() {
                Err(KernelError::runtime("This process is gone"))
            } else {
                process.begin_exchange(&message)
            }
        };
        if let Err(error) = begin {
            if error.message != "This process is already being asked" {
                let _ = self.stop(pid);
            }
            return Err(error);
        }
        let is_ping = message["operation"] == "ping";
        let start = std::time::Instant::now();
        let result = (|| {
            loop {
                let next =
                    process
                        .lock()
                        .unwrap()
                        .next_for(&thread, is_ping, Duration::from_millis(20));
                let frame = match next {
                    Ok(frame) => frame,
                    Err(error) => {
                        let _ = self.stop(pid);
                        return Err(error);
                    }
                };
                let Some(frame) = frame else {
                    self.step();
                    if is_ping && start.elapsed() > Duration::from_secs(1) {
                        return Err(KernelError::runtime("process_not_responding"));
                    }
                    continue;
                };
                match frame["event"].as_str() {
                    Some("notice") => {
                        let mut notice = frame["notice"].as_object().cloned().unwrap_or_default();
                        let kind = notice
                            .remove("kind")
                            .and_then(|v| v.as_str().map(str::to_owned))
                            .unwrap_or("capability.notice".into());
                        self.emit(
                            &kind,
                            Value::Object(notice),
                            Some(pid),
                            frame["turn_id"].as_str().unwrap_or(&thread),
                        );
                    }
                    Some("command") => {
                        let previous = self
                            .peer
                            .replace((pid, frame["thread"].as_str().unwrap_or(&thread).into()));
                        let result = if let Some(call) = frame.get("call") {
                            self.call(Some(pid), call)
                        } else {
                            let line = frame["line"].as_str().unwrap_or("");
                            if let Some(table) = self.tasks.get(&pid) {
                                table.lock().unwrap().first_mut().move_to(
                                    if line.starts_with("model run") {
                                        "using_model"
                                    } else {
                                        "wait_tool"
                                    },
                                    json!({"command":line}).as_object().unwrap().clone(),
                                );
                            }
                            self.execute(line)
                        };
                        self.peer = previous;
                        let reply = crate::process::process_runtime::runtime::command_result(
                            result,
                            frame["thread"].as_str().unwrap_or(""),
                            frame.get("call_id"),
                        );
                        process.lock().unwrap().send(&reply)?;
                    }
                    Some("pong") => {
                        if is_ping
                            && frame["seq"] == message["seq"]
                            && frame["pid"].as_i64() == Some(pid)
                        {
                            return Ok(frame);
                        }
                        if is_ping {
                            continue;
                        }
                    }
                    Some("result") => {
                        if !is_ping {
                            return Ok(frame);
                        }
                    }
                    Some("error") => {
                        return Err(KernelError::new(
                            frame["error_type"].as_str().unwrap_or("RuntimeError"),
                            frame["error"]
                                .as_str()
                                .unwrap_or("This process did not answer"),
                        ));
                    }
                    Some("closed") => {
                        let _ = self.stop(pid);
                        return Err(KernelError::runtime("This process is gone"));
                    }
                    _ => {
                        let _ = self.stop(pid);
                        return Err(KernelError::value("Invalid capability frame"));
                    }
                }
            }
        })();
        {
            let mut process = process.lock().unwrap();
            process.end_exchange();
        }
        result
    }
    pub fn ping(&mut self, pid: i64) -> Result<Value> {
        self.ping_seq += 1;
        let channel = crate::calculate::measure::channel(&self.grants(pid));
        self.ask(
            pid,
            json!({"operation":"ping","pid":pid,"seq":self.ping_seq,"channel":channel}),
        )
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
        pid: i64,
        kind: &str,
        body: Value,
        selector: &str,
        with_model: bool,
    ) -> Result<Value> {
        if !selector.is_empty() {
            if !with_model || !body.is_string() {
                return Err(parser::usage(
                    "usage: load tool <full pid> with model <address> -- <question>",
                ));
            }
            let grants = self.grants(pid);
            access::memory_contents(&mut self.pool, &grants, selector)?;
        }
        let table = self
            .tasks
            .get(&pid)
            .cloned()
            .ok_or_else(|| parser::usage("No such open process"))?;
        if let Some(text) = body.as_str()
            && with_model
        {
            table.lock().unwrap().note_arrival(text);
        } else {
            table.lock().unwrap().first_mut().move_to(
                "wait_tool",
                json!({"operation":"load","kind":kind})
                    .as_object()
                    .unwrap()
                    .clone(),
            );
        }
        let mut address = String::new();
        if with_model && let Some(text) = body.as_str() {
            address = self
                .remember(pid, "user", text, "asked")?
                .unwrap_or_default();
        }
        if self.book.records.contains_key(&pid) {
            let grants = self.grants(pid);
            let system = access::memory_system(&mut self.pool, &grants)?;
            let channel = crate::calculate::measure::channel(&grants);
            let peers = self
                .book
                .records
                .values()
                .filter(|r| {
                    r.pid != pid
                        && !matches!(r.status, RecordStatus::Closed | RecordStatus::Closing)
                        && r.room.get("channel").and_then(Value::as_str) == Some(channel.as_str())
                        && !channel.is_empty()
                })
                .count();
            let activity = self.activity(pid)?.unwrap_or_default();
            let context_limit = self.drive.cores.context_limit();
            let pressure = crate::calculate::measure::measure(
                &system,
                context_limit as i64,
                &channel,
                peers,
                activity
                    .get("activity")
                    .and_then(Value::as_str)
                    .unwrap_or("sleeping"),
            );
            crate::load_balancing::relieve::relieve(&mut table.lock().unwrap(), &pressure, true);
        }
        self.note(pid, "self", "", "")?;
        let result=self.ask(pid,json!({"operation":"load","kind":kind,"body":body,"pid":pid,"address":address,"selector":selector}));
        let outcome: Result<Value> = (|| {
            let reply = result?;
            for row in reply["rows"].as_array().into_iter().flatten() {
                if let Some(kind) = row["kind"].as_str() {
                    self.remember(pid, kind, row["content"].as_str().unwrap_or(""), "")?;
                }
            }
            let value = reply["result"].clone();
            let text = output_text(&value);
            self.journal(json!({"kind":"result","pid":pid,"text":text}));
            if with_model && body.is_string() {
                self.remember(pid, "model", &text, "")?;
            } else if kind == "tool" {
                self.remember(pid, "tool", &text, "")?;
            }
            Ok(value)
        })();
        match &outcome {
            Ok(value) => {
                table
                    .lock()
                    .unwrap()
                    .first_mut()
                    .land(value.clone(), "done", Default::default())
            }
            Err(error) => table.lock().unwrap().first_mut().land(
                json!(error.message),
                "done",
                json!({"error":error.message}).as_object().unwrap().clone(),
            ),
        };
        if self.alive(pid) {
            self.note(pid, "sleeping", "", "")?;
        }
        if self.once.contains(&pid) {
            self.stop(pid)?;
        }
        outcome
    }
    pub fn call(&mut self, pid: Option<i64>, call: &Value) -> Result<Value> {
        let op = call["operation"]
            .as_str()
            .ok_or_else(|| KernelError::value("call must include operation"))?;
        let args = &call["arguments"];
        match op {
            "compute.denial_in_output" => {
                let signatures: Vec<String> = serde_json::from_value(args["signatures"].clone())?;
                Ok(json!(crate::environment::confine::denial_in_output(
                    args["exit_code"].as_i64().unwrap_or(0) as i32,
                    args["stderr"].as_str().unwrap_or(""),
                    &signatures
                )))
            }
            "memory.parse_selector" => {
                let allowed: Vec<String> = if args["allowed"].is_array() {
                    serde_json::from_value(args["allowed"].clone())?
                } else {
                    crate::scheduler::memory_space::CLASSES
                        .iter()
                        .map(|s| (*s).into())
                        .collect()
                };
                let parsed = crate::scheduler::memory_space::parse_selector(
                    args["selector"].as_str().unwrap_or(""),
                    &allowed,
                )?;
                Ok(json!(
                    parsed
                        .into_iter()
                        .map(|s| json!([s.scope, s.class_name, s.start, s.end]))
                        .collect::<Vec<_>>()
                ))
            }
            "hypermedia.parse_uri" => Ok(json!(crate::hypermedia::uri::parse_resource_uri(
                args["uri"].as_str().unwrap_or("")
            )?)),
            "communication.syntax" => {
                let text = args["text"].as_str().unwrap_or("");
                Ok(
                    json!({"command":crate::communication::page::looks_like_command(text),"pointer":crate::communication::page::pointer_payload(text)}),
                )
            }
            "root" => Ok(json!(self.root)),
            _ => {
                let pid = pid.ok_or_else(|| {
                    KernelError::permission("This operation requires a capability connection")
                })?;
                let process = self
                    .processes
                    .get(&pid)
                    .ok_or_else(|| KernelError::permission("No such capability connection"))?;
                let room = process.lock().unwrap().activation.room.clone();
                match op {
                    "identity.resolve_secret" => Ok(json!(
                        room.identity
                            .resolve_secret(args["name"].as_str().unwrap_or(""))?
                    )),
                    "file.resolve" | "file.read_text" | "file.write_text" => {
                        let door = crate::environment::file_io::FileDoor {
                            filesystem: &room.filesystem,
                        };
                        let base = args["base"].as_str().map(Path::new);
                        let path = args["path"].as_str().unwrap_or("");
                        match op {
                            "file.resolve" => {
                                Ok(json!(door.resolve(path, args["write"] == true, base)?))
                            }
                            "file.read_text" => Ok(json!(door.read_text(path, base)?)),
                            _ => Ok(json!(door.write_text(
                                path,
                                args["content"].as_str().unwrap_or(""),
                                base
                            )?)),
                        }
                    }
                    "compute.prepare" | "compute.run" => {
                        let argv: Vec<String> = serde_json::from_value(args["argv"].clone())?;
                        let permit = crate::environment::compute::prepare(
                            &room,
                            &self.root,
                            &argv,
                            args["cwd"].as_str().unwrap_or(&room.shell.cwd),
                            args["timeout_seconds"].as_f64(),
                        )?;
                        if op == "compute.prepare" {
                            Ok(serde_json::to_value(permit)?)
                        } else {
                            Ok(
                                json!({"completed":crate::environment::compute::run(&permit)?,"permit":permit}),
                            )
                        }
                    }
                    _ => Err(KernelError::value(format!(
                        "Unknown kernel operation: {op}"
                    ))),
                }
            }
        }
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
