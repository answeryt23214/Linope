use crate::command::grammar::dispatch::{self, Command, commands};
use crate::command::grammar::parser::{self, usage};
use crate::command::process::listen::Payload;
use crate::command::process::show::Show;
use crate::communication::identity::Identity;
use crate::process::instance::Instance;
use crate::resource::pool::ResourcePool;
use crate::runtime::{KernelRuntime, Reply, rid};
use crate::{
    Result,
    file_system::{message::FileMessage, paths},
    hypermedia::http_server::{HostedResourceServer, ResourceServer},
};
use serde_json::{Value, json};
use std::time::Instant;

impl KernelRuntime {
    pub(crate) fn show_process(
        &mut self,
        caller: &Identity,
        request: &str,
        show: &Show,
    ) -> Result<Value> {
        use crate::hypermedia::memory_page::fragment;
        let target = self.by_pid(&show.pid)?;
        if !self.visible_instance(caller, &target) {
            return Err(usage("Target not authorized"));
        }
        let selector = show.selector.as_str();
        let turn = if caller.role == "model_tool" {
            let id = self
                .roots
                .get(request)
                .ok_or_else(|| usage("Inactive model turn"))?;
            if self.turn_identity(id)?.instance_id != target.instance_id || selector.is_empty() {
                return Err(usage("Select an address in the current process"));
            }
            Some(id)
        } else {
            None
        };
        if let Some(key) = selector
            .strip_prefix("result/")
            .filter(|s| !s.is_empty() && s.bytes().all(|b| b.is_ascii_hexdigit()))
        {
            let entry = self
                .pool
                .store
                .memory
                .results
                .get(&target.instance_id)
                .and_then(|r| {
                    r.entries
                        .iter()
                        .find(|e| e.reference == key && (e.committed || turn == Some(&e.turn)))
                })
                .ok_or_else(|| usage("Process result expired"))?;
            if show.version.is_some_and(|v| v != 1) {
                return Err(usage("Context version mismatch"));
            }
            let owner = self
                .sessions
                .identity_of(&self.epoch, &target.connection_id)?;
            if !self.valid_source(&owner, entry) {
                return Err(usage("Context permission revoked"));
            }
            if let Some(id) = turn {
                self.continuations
                    .get_mut(id)
                    .unwrap()
                    .pin_result(request, entry)?;
            }
            return fragment(&entry.text, show).map(Value::String);
        }
        if let Some(id) = turn {
            let snapshot = self
                .snapshots
                .get(id)
                .ok_or_else(|| usage("History unavailable"))?;
            let grant = self.verify_grant(caller, &snapshot.handle, "read")?;
            if grant.resource_id != snapshot.resource {
                return Err(usage("History access revoked"));
            }
            let selected = crate::scheduler::memory_space::authorize_selector(&[grant], selector)?;
            let text =
                snapshot.selected_text(&mut self.pool.store.memory, &selected, show.version)?;
            return fragment(&text, show).map(Value::String);
        }
        if show.lines.is_some() || show.version.is_some() || show.offset != 0 {
            return Err(usage("Expected a process result selector"));
        }
        let grants = self.pool.grants_for(target.pid)?.to_vec();
        let page = crate::scheduler::access::memory_contents(&mut self.pool, &grants, selector)?;
        self.publish_expired(&target, &grants)?;
        if !selector.is_empty() {
            return page.ok_or_else(|| usage("No authorized memory resource"));
        }
        let mut document = self.process_document(&target)?;
        if let (Some(document), Some(Value::Object(memory))) = (document.as_object_mut(), page) {
            document.extend(memory);
        }
        Ok(document)
    }

    pub(crate) fn execute_command(
        &mut self,
        caller: &Identity,
        msg: &FileMessage,
    ) -> Result<Value> {
        if caller.role == "admin" {
            return self.execute_once(caller, msg);
        }
        use sha2::{Digest, Sha256};
        let request = msg.params["request_id"]
            .as_str()
            .filter(|s| !s.is_empty() && paths::safe_key(s) == *s)
            .ok_or_else(|| usage("Missing command request ID"))?;
        let key = format!("{}_{}", caller.instance_id, request);
        let mut input = msg.params.clone();
        input.as_object_mut().unwrap().remove("deadline_ms");
        let fingerprint: [u8; 32] = Sha256::digest(input.to_string().as_bytes()).into();
        if let Some((previous, value)) = self.reviews.submissions.get(&key) {
            if *previous != fingerprint {
                return Err(usage("Request identifier reused with different parameters"));
            }
            return value
                .clone()
                .unwrap_or_else(|| Ok(json!({"status":"pending"})));
        }
        if let Some(parent) = msg.params.get("parent_request_id").and_then(Value::as_str) {
            let owner = self.execution(caller, parent)?;
            self.track_child(parent, &key);
            self.set_task_state(&owner, "wait_tool");
            if self.broker.is_cancelled(parent) || self.expired(parent) {
                return Err(usage("Cancelled"));
            }
        }
        let result = self.execute_once(caller, msg);
        if !self.defer_reply {
            self.roots.remove(&key);
        }
        let completed = (!self.defer_reply).then(|| crate::runtime::jobs::replay(&result));
        self.reviews
            .submissions
            .insert(key, (fingerprint, completed));
        result
    }
    fn execute_once(&mut self, caller: &Identity, msg: &FileMessage) -> Result<Value> {
        let id = msg.params["request_id"]
            .as_str()
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .unwrap_or_else(rid);
        if paths::safe_key(&id) != id {
            return Err(usage("Invalid request_id"));
        }
        let id = if caller.role == "admin" {
            id
        } else {
            if msg.params.get("expected_epoch").is_none() {
                return Err(usage("A process command requires the current kernel epoch"));
            }
            format!("{}_{}", caller.instance_id, id)
        };
        if caller.role == "admin" && !self.seen.insert(id.clone()) {
            return Err(usage("Duplicate or invalid request_id"));
        }
        let reply = Reply {
            caller: caller.clone(),
            rpc: msg.id.clone(),
            id,
        };
        self.accept_clock(&reply.id);
        let args = dispatch::parse(&msg.params)?;
        if let Some(epoch) = msg.params.get("expected_epoch")
            && epoch != &self.epoch
        {
            return Err(usage("Kernel restarted. Select a current process."));
        }
        if let Some(instance) = msg.params.get("expected_instance_id") {
            let pid = match &args {
                Command::Load(l) => &l.pid,
                Command::Stop { pid, .. }
                | Command::Ping(pid)
                | Command::Show(Show { pid, .. })
                | Command::Ask { pid, .. } => pid,
                _ => return Err(usage("Unexpected instance binding")),
            };
            if instance != &self.by_pid(pid)?.instance_id {
                return Err(usage("Process instance changed"));
            }
        }
        if caller.role != "admin" {
            match &args {
                Command::Start { model: false, args } if args.len() == 1 => {
                    self.require_target(caller, "start", &args[0])?
                }
                Command::Load(load)
                    if matches!(&load.payload,Payload::Message{kind,selector,body,with_model:false} if kind=="tool" && selector.is_empty() && body.is_object())
                        && msg.params["expected_instance_id"].is_string() => {}
                Command::Stop { .. } => {}
                _ => return Err(usage("Operation is not authorized for this process")),
            }
        }
        if matches!(
            args,
            Command::Load(_) | Command::Ask { .. } | Command::ModelRun(_)
        ) {
            let now = chrono::Utc::now().timestamp_millis();
            let remaining = match msg.params.get("deadline_ms") {
                Some(end) => end
                    .as_i64()
                    .ok_or_else(|| usage("Invalid deadline"))?
                    .saturating_sub(now),
                None => 329_000,
            };
            if remaining <= 0 || self.broker.is_cancelled(&reply.id) {
                let result = Err(usage("Request expired or cancelled"));
                self.command_event(&reply, None, &result);
                return result;
            }
            self.deadlines.insert(
                reply.id.clone(),
                Instant::now() + std::time::Duration::from_millis(remaining.min(329_000) as u64),
            );
        }
        let value = self.review_or_invoke(reply.clone(), args);
        if !self.defer_reply && caller.role == "admin" {
            self.command_event(&reply, None, &value);
        }
        value
    }
    pub(crate) fn invoke(&mut self, reply: &Reply, command: &Command) -> Result<Value> {
        use Command::*;
        match command {
            Help => Ok(json!({"commands":commands()})),
            Create(args) => {
                let created = crate::command::file::create::parse(args)?;
                self.safe_path(&created.path)?;
                crate::environment::file_io::create_file(
                    &self.workspace,
                    &created.path,
                    created
                        .assignment
                        .as_ref()
                        .map(|(key, value)| (key.as_str(), value.as_str())),
                )
            }
            Environment(path) => {
                let path = self.safe_path(path)?;
                let secrets = crate::environment::file_io::read_credentials(&path)?;
                if !self.credential_files.contains(&path) {
                    self.credential_files.push(path.clone());
                }
                self.environment = path.to_string_lossy().into();
                self.secrets = secrets;
                Ok(json!({"env_file":path}))
            }
            Memory(args) => {
                if let Some(path) = args.get(3) {
                    self.safe_path(path)?;
                }
                if args.len() > 1 && !self.instances.is_empty() {
                    return Err(usage(
                        "Stop running processes before changing the memory backend",
                    ));
                }
                let selected = crate::command::memory::backend::parse(args)?;
                let (name, stored) = match selected {
                    crate::command::memory::backend::Backend::Show => {
                        crate::resource::memory::backends::configured_backend(&self.workspace)?
                    }
                    crate::command::memory::backend::Backend::Set { name, path } => {
                        crate::resource::memory::backends::use_backend(
                            &name,
                            &path,
                            &self.workspace,
                        )?;
                        (name, path)
                    }
                };
                if args.len() > 1 {
                    self.pool = ResourcePool::configured(&self.workspace)?;
                }
                Ok(json!({"backend": name, "path": stored}))
            }
            Cores(_) if self.drive.busy() => Err(usage("model_busy")),
            Cores(count) => self.cores.set_count(*count),
            Start { args, model } => self.schedule_start(reply, args, *model),
            ModelRun(body) => self.model_request(
                &reply.caller,
                reply.rpc.clone(),
                body,
                Some(reply.id.clone()),
                None,
            ),
            Models => self.model_list(),
            List => self.list(&reply.caller),
            Stop { pid, started } => {
                let target = self.by_pid(pid)?;
                self.stop_external(
                    &reply.caller,
                    &json!({"instance_id": target.instance_id, "started": started}),
                )
            }
            Ping(pid) => {
                let target = self.by_pid(pid)?;
                if !self.visible_instance(&reply.caller, &target) {
                    return Err(usage("Target not authorized"));
                }
                Ok(json!({"pong":target.ready}))
            }
            Show(show) => self.show_process(&reply.caller, &reply.id, show),
            Load(load) => {
                let target = self.by_pid(&load.pid)?;
                match &load.payload {
                    Payload::Prompt(file) => self.load_prompt(&target, file),
                    Payload::Message {
                        kind,
                        body,
                        selector,
                        with_model,
                    } => {
                        // The root survives a pinned queue wait. Nested loads report back
                        // to that same turn instead of starting a second inference loop.
                        let start = *with_model && !self.roots.contains_key(&reply.id);
                        if start {
                            if reply.caller.role != "admin" {
                                return Err(usage("Model access denied"));
                            }
                            if !self.instances.get(&self.provider).is_some_and(|p| p.ready) {
                                return Err(usage("model_not_configured: model use <card>"));
                            }
                            self.continuations
                                .insert(reply.id.clone(), Default::default());
                        }
                        let result =
                            self.deliver(reply, target, kind, body.clone(), selector, None);
                        if start && (result.is_err() || !self.defer_reply) {
                            self.continuations.remove(&reply.id);
                        }
                        result
                    }
                }
            }
            Ask { pid, body } => {
                let target = self.by_pid(pid)?;
                let senders: Vec<_> = self
                    .instances
                    .values()
                    .filter(|i| {
                        i.pid != target.pid && i.ready && !self.services.contains(&i.instance_id)
                    })
                    .map(|i| i.pid)
                    .collect();
                if senders.len() != 1 {
                    return Err(usage("A task needs exactly one sender"));
                }
                self.deliver(reply, target, "message", json!(body), "", Some(senders[0]))
            }
            Trace(pid) => self.trace(*pid),
            Log(Some(pid)) => crate::trace::journal::read(
                &self.workspace,
                Some((*pid, self.current_instance(*pid)?)),
            ),
            Log(None) => crate::trace::journal::read(&self.workspace, None),
            Resource(args) => self.control_resource(args),
            ServiceStart(pids) => {
                let members = pids
                    .iter()
                    .map(|pid| self.by_pid(pid))
                    .collect::<Result<Vec<_>>>()?;
                if members.iter().any(|i| {
                    self.services.contains(&i.instance_id) || i.capability.starts_with("tools.")
                }) {
                    return Err(usage("Cannot group tools or internal services"));
                }
                self.groups.start(&self.workspace, &members)
            }
            ServiceLoad { id, body } => {
                let target = self.groups.select(*id, &self.instances)?;
                self.deliver(reply, target, "tool", parser::body_value(body), "", None)
            }
        }
    }
    pub(crate) fn process_document(&self, instance: &Instance) -> Result<Value> {
        let record = self
            .book
            .records
            .get(&instance.pid)
            .cloned()
            .ok_or_else(|| crate::KernelError::new("LookupError", "No such process instance"))?;
        let activity = crate::trace::activity::ActivityLog {
            path: self.workspace.join(".linope/activity.jsonl"),
        }
        .latest(instance.pid)
        .ok()
        .flatten()
        .and_then(|row| {
            row.get("activity")
                .and_then(Value::as_str)
                .map(str::to_owned)
        })
        .unwrap_or_default();
        let page = crate::hypermedia::process_page::process_page(&record, &activity, "", "", &[]);
        let mut document = crate::hypermedia::memory_page::page_document(&page);
        if let Some(object) = document.as_object_mut() {
            object.insert("description".into(), json!(record.capability_id));
            object.insert(
                "status".into(),
                json!(if activity.is_empty() {
                    "sleeping"
                } else {
                    &activity
                }),
            );
        }
        Ok(document)
    }

    pub(crate) fn by_pid(&self, pid: &str) -> Result<Instance> {
        let pid = crate::command::process::listen::parse_pid(pid)?;
        self.instances
            .values()
            .find(|v| v.pid == pid && v.ready)
            .cloned()
            .ok_or_else(|| usage(format!("No ready process: {pid}")))
    }

    pub(crate) fn control_resource(&mut self, args: &[String]) -> Result<Value> {
        use crate::command::resource::{ResourceAction, parse};
        match parse(args)? {
            ResourceAction::Stop => Ok(json!({"stopped": self.resource_server.take().is_some()})),
            ResourceAction::Serve(spec) => {
                if self.resource_server.is_some() {
                    return Err(usage("Resource server already running"));
                }
                let mut server = ResourceServer::bind(&self.workspace, "", &spec.host, spec.port)?;
                self.link_server(&mut server);
                let address = json!({"host": server.host, "port": server.port});
                self.resource_server = Some(HostedResourceServer::start(server));
                Ok(address)
            }
        }
    }
}
