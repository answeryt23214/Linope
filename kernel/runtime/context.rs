//! Context queries and the handoff from a finished request into the archive.
use crate::runtime::KernelRuntime;
use crate::{
    KernelError, Result,
    communication::identity::Identity,
    file_system::{
        archive,
        context::{self, SealedContext},
        message::{FileMessage, Provenance},
    },
    resource::access,
    scheduler::memory_space::ContextRef,
};
use serde_json::{Value, json};

impl KernelRuntime {
    pub(crate) fn note_reads(
        &mut self,
        caller: &Identity,
        resource_id: &str,
        value: &Value,
        id: &str,
    ) {
        let Some(exec) = self
            .broker
            .inflight
            .get(id)
            .map(|job| &job.target)
            .filter(|exec| exec.instance_id == caller.instance_id)
        else {
            return;
        };
        let refs = crate::scheduler::access::refs_from_read(
            resource_id,
            value,
            caller.pid,
            &caller.instance_id,
            &exec.task_id,
            id,
        );
        if let Some(live) = self
            .lives
            .get_mut(&(caller.instance_id.clone(), id.to_owned()))
        {
            context::note_reads(live, refs);
        }
    }

    pub(crate) fn complete_live(
        &mut self,
        execution: &crate::trace::context::ExecutionContext,
        status: &str,
        output: Value,
    ) {
        let key = (execution.instance_id.clone(), execution.request_id.clone());
        let mut sealed = self
            .lives
            .remove(&key)
            .unwrap_or_else(|| SealedContext::from_execution(execution, Value::Null));
        self.apply_clock(&mut sealed, status, &output);
        context::finish(&mut sealed, &execution.task_id, status, output);
        if let Err(e) = self.archive_jobs.seal(sealed) {
            self.archive_error(e);
        }
    }
    pub(crate) fn archive_error(&mut self, error: KernelError) {
        self.sessions.publish(
            "archive.failed",
            "kernel",
            None,
            json!({"error":error.message}),
        );
        self.note_diagnostic(
            "warn",
            "kernel",
            "archive.failed",
            json!({"error":error.message}),
        );
    }
    pub(crate) fn drain_archives(&mut self) -> Result<()> {
        if let Some(update) = self.archive_jobs.receive() {
            for row in update.local.messages {
                self.index.upsert_message(row);
            }
            for row in update.local.requests {
                self.index.upsert(row);
            }
            if let Err(e) = update.published {
                self.archive_error(e);
            }
            match update.revisions {
                Ok(revs) => {
                    archive::apply(&mut self.index, &revs);
                    for (job, revision) in revs {
                        if let archive::Job::Request {
                            epoch,
                            instance,
                            request,
                        } = job
                            && let Some(row) = self.index.requests.iter().find(|r| {
                                r.kernel_epoch == epoch
                                    && r.instance_id == instance
                                    && r.request_id == request
                            })
                        {
                            self.sessions.publish_context(
                                "context.archived",
                                &instance,
                                Some(row.pid).filter(|p| *p > 0),
                                row.task_ids.first().map(String::as_str).unwrap_or(""),
                                &request,
                                json!({"archive":revision,"status":row.status}),
                            );
                        }
                    }
                }
                Err(e) => self.archive_error(e),
            }
        }
        if let Err(e) = self.archive_jobs.dispatch() {
            self.archive_error(e);
        }
        Ok(())
    }

    pub(crate) fn recover_archives(&mut self) -> Result<()> {
        archive::recover(&mut self.index, &self.fs_root)?;
        if self.index.next_order > 0 || archive::backlog(&self.index) > 0 {
            self.archive_jobs.recovering(&self.index);
            self.drain_archives()?;
        }
        Ok(())
    }

    fn new_record(message: FileMessage) -> context::StoredRecord {
        let producer = message.producer.clone().unwrap_or_default();
        let id = format!("rec_{}", crate::resource::lease::random_hex(8));
        context::StoredRecord {
            relative: context::record_relative(&producer.instance_id, &producer.request_id, &id),
            id,
            depends_on: message.depends_on.clone(),
            message,
            producer,
            status: "pending".into(),
            revision: String::new(),
        }
    }

    pub(crate) fn persist_context(&mut self, caller: &Identity, message: &mut FileMessage) {
        if let Err(e) = self.persist_record(caller, message) {
            self.archive_error(e);
        }
    }

    pub(crate) fn persist_record(
        &mut self,
        caller: &Identity,
        message: &mut FileMessage,
    ) -> Result<Option<String>> {
        if !message.enters_context() {
            return Ok(None);
        }
        crate::file_system::gateway::accept_record(message)?;
        let response = message.method.is_none();
        // The provider inbox and the model worker completion describe the same
        // output. Keep both request links pointing at its one canonical record.
        if response
            && message.producer.as_ref().is_some_and(|p| p.kind == "model")
            && self.models.contains_key(&message.request_id)
            && let Some(id) = self
                .clocks
                .get(&message.request_id)
                .and_then(|c| c.output_record_id.clone())
        {
            return Ok(Some(id));
        }
        let mut stored_message = message.clone();
        stored_message.redact_secrets();
        if stored_message.kernel_epoch.is_empty() {
            stored_message.kernel_epoch = self.epoch.clone();
        }
        if stored_message.producer.is_none() {
            let capability = self
                .instances
                .get(&caller.instance_id)
                .map(|instance| instance.capability.clone())
                .unwrap_or_default();
            let kind = match caller.role.as_str() {
                "admin" => "kernel",
                "model" | "model_tool" => "model",
                _ => "plugin",
            };
            let request_id = if !stored_message.request_id.is_empty() {
                stored_message.request_id.clone()
            } else {
                stored_message
                    .id
                    .as_ref()
                    .and_then(|id| match id {
                        Value::String(text) => Some(text.clone()),
                        Value::Number(number) => Some(number.to_string()),
                        _ => None,
                    })
                    .unwrap_or_else(|| "request".into())
            };
            stored_message.request_id = request_id.clone();
            stored_message.instance_id = caller.instance_id.clone();
            stored_message.pid = Some(caller.pid);
            stored_message.producer = Some(Provenance {
                kind: kind.into(),
                capability,
                instance_id: caller.instance_id.clone(),
                pid: caller.pid,
                request_id,
                revision: String::new(),
                policy: "allow".into(),
            });
        }
        if response
            && let Some(job) = self.broker.inflight.get(&stored_message.request_id)
            && self.models.contains_key(&job.parent_request_id)
            && let Some(producer) = stored_message.producer.as_mut()
        {
            producer.kind = "model".into();
        }
        let record = Self::new_record(stored_message);
        let id = record.id.clone();
        self.attach_record(
            &record.producer.instance_id,
            &record.producer.request_id,
            &id,
            !response,
        );
        if response
            && let Some(job) = self.broker.inflight.get(&record.message.request_id)
            && self.models.contains_key(&job.parent_request_id)
        {
            let parent = job.parent_request_id.clone();
            self.attach_record(&record.producer.instance_id, &parent, &id, false);
        }
        self.archive_jobs.record(record)?;
        Ok(Some(id))
    }

    pub(crate) fn accept_clock(&mut self, request_id: &str) {
        if request_id.is_empty() || self.clocks.contains_key(request_id) {
            return;
        }
        self.clocks.insert(
            request_id.to_owned(),
            crate::runtime::kernel::RequestClock {
                accepted: std::time::Instant::now(),
                queued: None,
                dispatched: None,
                started_at: crate::resource::memory::runtime::now(),
                dispatched_at: None,
                input_record_id: None,
                output_record_id: None,
                reused: false,
                user_wait_ended: false,
            },
        );
    }
    pub(crate) fn queue_clock(&mut self, request_id: &str) {
        self.accept_clock(request_id);
        if let Some(clock) = self.clocks.get_mut(request_id)
            && clock.queued.is_none()
        {
            clock.queued = Some(std::time::Instant::now());
        }
    }
    pub(crate) fn dispatch_clock(&mut self, request_id: &str) {
        self.accept_clock(request_id);
        if let Some(clock) = self.clocks.get_mut(request_id)
            && clock.dispatched.is_none()
        {
            clock.dispatched = Some(std::time::Instant::now());
            clock.dispatched_at = Some(crate::resource::memory::runtime::now());
        }
    }
    pub(crate) fn reuse_clock(&mut self, request_id: &str) {
        self.accept_clock(request_id);
        if let Some(clock) = self.clocks.get_mut(request_id) {
            clock.reused = true;
        }
    }
    pub(crate) fn end_user_wait(&mut self, request_id: &str) {
        self.accept_clock(request_id);
        if let Some(clock) = self.clocks.get_mut(request_id) {
            clock.user_wait_ended = true;
        }
    }
    fn attach_record(&mut self, instance_id: &str, request_id: &str, record_id: &str, input: bool) {
        if let Some(live) = self
            .lives
            .get_mut(&(instance_id.to_owned(), request_id.to_owned()))
        {
            if input {
                live.input_record_id = Some(record_id.to_owned());
            } else {
                live.output_record_id = Some(record_id.to_owned());
            }
        }
        self.accept_clock(request_id);
        if let Some(clock) = self.clocks.get_mut(request_id) {
            if input {
                clock.input_record_id = Some(record_id.to_owned());
            } else {
                clock.output_record_id = Some(record_id.to_owned());
            }
        }
    }
    fn apply_clock(&mut self, sealed: &mut SealedContext, status: &str, output: &Value) {
        let request_id = sealed.request_id.clone();
        self.accept_clock(&request_id);
        let root = self
            .roots
            .get(&request_id)
            .cloned()
            .unwrap_or_else(|| request_id.clone());
        sealed.root_request_id = root;
        if let Some(clock) = self.clocks.get(&request_id) {
            sealed.started_at = Some(clock.started_at.clone());
            sealed.dispatched_at = clock.dispatched_at.clone();
            sealed.input_record_id = clock
                .input_record_id
                .clone()
                .or(sealed.input_record_id.clone());
            sealed.output_record_id = clock
                .output_record_id
                .clone()
                .or(sealed.output_record_id.clone());
            sealed.reused = clock.reused;
            sealed.user_wait_ended = clock.user_wait_ended;
            sealed.duration_ms = Some(clock.accepted.elapsed().as_millis() as u64);
            sealed.wait_ms = Some(match (clock.queued, clock.dispatched) {
                (Some(queued), Some(dispatched)) => {
                    dispatched.saturating_duration_since(queued).as_millis() as u64
                }
                (Some(queued), None) => queued.elapsed().as_millis() as u64,
                _ => 0,
            });
            sealed.rtt_ms = clock
                .dispatched
                .map(|started| started.elapsed().as_millis() as u64);
        }
        sealed.finished_at = Some(crate::resource::memory::runtime::now());
        sealed.reply_status = if status == "failed" {
            "error".into()
        } else if sealed.reused {
            "reused".into()
        } else if sealed.dispatched_at.is_some() {
            "received".into()
        } else {
            "none".into()
        };
        sealed.business_status = if status == "cancelled" {
            "unknown".into()
        } else {
            context::classify_business(output).into()
        };
    }

    pub(crate) fn note_diagnostic(&mut self, level: &str, source: &str, event: &str, data: Value) {
        let Some(log) = &self.diagnostics else {
            return;
        };
        log.record(
            level,
            source,
            event,
            data.as_object().cloned().unwrap_or_default(),
        );
    }

    pub(crate) fn drain_all_plugin_io(&mut self) {
        let ids: Vec<_> = self.plugin_io.keys().cloned().collect();
        for id in ids {
            self.drain_plugin_io(&id);
        }
    }

    pub(crate) fn drain_plugin_io(&mut self, instance_id: &str) {
        let mut chunks = Vec::new();
        if let Some(capture) = self.plugin_io.get(instance_id) {
            while let Ok(chunk) = capture.rx.try_recv() {
                chunks.push(chunk);
            }
        }
        if chunks.is_empty() {
            return;
        }
        let tail = self.stderr_tails.entry(instance_id.to_owned()).or_default();
        for chunk in chunks {
            tail.extend(chunk);
        }
        let mut lines = Vec::new();
        while let Some(pos) = tail.iter().position(|b| *b == b'\n') {
            let line: Vec<u8> = tail.drain(..=pos).collect();
            lines.push(line);
        }
        if tail.len() > 8192 {
            let overflow = std::mem::take(tail);
            lines.push(overflow);
        }
        let pid = self.instances.get(instance_id).map(|i| i.pid);
        let capability = self
            .instances
            .get(instance_id)
            .map(|i| i.capability.clone())
            .unwrap_or_default();
        for line in lines {
            let text = String::from_utf8_lossy(&line);
            let (safe, truncated) = crate::trace::journal::redact_diagnostic(text.trim(), 8192);
            self.note_diagnostic(
                "warn",
                "stderr",
                "process.stderr",
                json!({
                    "instance_id": instance_id,
                    "pid": pid,
                    "capability": capability,
                    "text": safe,
                    "truncated": truncated,
                    "bytes": line.len(),
                }),
            );
        }
    }

    pub(crate) fn accept_diagnostic_batch(
        &mut self,
        caller: &Identity,
        params: &Value,
    ) -> Result<Value> {
        if caller.role != "capability" {
            return Err(KernelError::permission(
                "Only a capability process can submit diagnostics",
            ));
        }
        let request_id = params["request_id"].as_str().unwrap_or("");
        let verified = if request_id.is_empty() {
            None
        } else {
            self.broker.inflight.get(request_id).and_then(|job| {
                (job.target_instance == caller.instance_id).then(|| job.target.clone())
            })
        };
        let events = params["batch"]
            .as_array()
            .cloned()
            .or_else(|| params["notice"]["events"].as_array().cloned())
            .unwrap_or_else(|| vec![params["notice"].clone()]);
        for event in events.into_iter().take(32) {
            let level = event["level"].as_str().unwrap_or("debug");
            let name = event["event"].as_str().unwrap_or("plugin.debug");
            let summary = event["summary"].as_str().unwrap_or("");
            let (safe, truncated) = crate::trace::journal::redact_diagnostic(summary, 8192);
            self.note_diagnostic(
                level,
                "plugin",
                name,
                json!({
                    "instance_id": caller.instance_id,
                    "pid": caller.pid,
                    "request_id": verified.as_ref().map(|e| e.request_id.clone()),
                    "task_id": verified.as_ref().map(|e| e.task_id.clone()),
                    "unlinked": verified.is_none() && !request_id.is_empty(),
                    "summary": safe,
                    "truncated": truncated,
                }),
            );
        }
        Ok(Value::Null)
    }

    pub(crate) fn capability_list(&self, caller: &Identity, params: &Value) -> Result<Value> {
        if let Some(prompt) = params.get("prompt") {
            return self.capability_prompt(caller, prompt);
        }
        let mut capabilities = Vec::new();
        for id in self.plugins.catalog_ids() {
            let package = self.plugins.get(&id)?;
            let running = self.instances.values().find(|instance| {
                instance.capability == id && self.visible_instance(caller, instance)
            });
            let reason = package
                .unavailable
                .clone()
                .or_else(|| self.policies.plugin_reason(&id).map(str::to_owned))
                .unwrap_or_default();
            let disabled = !reason.is_empty();
            let mut links = Vec::new();
            if !disabled {
                if let Some(instance) = running
                    && instance.ready
                    && (caller.role == "admin" || self.tool_grant(caller, instance, false).is_ok())
                {
                    links.push(json!({
                        "rel": "call",
                        "method": "command.execute",
                        "params": {"argv":["load","tool",instance.pid.to_string(),"--"],"expected_epoch":self.epoch,"expected_instance_id": instance.instance_id},
                        "handle": instance.instance_id,
                    }));
                } else if self.require_target(caller, "start", &id).is_ok() {
                    links.push(json!({
                        "rel": "start",
                        "method": "command.execute",
                        "params": {"argv":["process","start",id],"expected_epoch":self.epoch},
                        "handle": id,
                    }));
                }
            }
            capabilities.push(json!({
                "id": id,
                "purpose": package.purpose(),
                "parameters": package.descriptor["schemas"].clone(),
                "instance_id": running.map(|instance| instance.instance_id.clone()),
                "pid": running.map(|instance| instance.pid),
                "ready": running.map(|instance| instance.ready).unwrap_or(false),
                "disabled": disabled,
                "reason": reason,
                "note": if disabled {
                    "无产物"
                } else if running.is_none() {
                    "未启动"
                } else {
                    ""
                },
                "_links": links,
            }));
        }
        Ok(json!({"capabilities": capabilities}))
    }

    fn capability_prompt(&self, caller: &Identity, prompt: &Value) -> Result<Value> {
        let id = prompt["id"].as_str().unwrap_or("");
        let instance_id = prompt["instance_id"].as_str().unwrap_or("");
        if id.is_empty() || instance_id.is_empty() {
            return Err(KernelError::value(
                "Prompt request needs id and instance_id",
            ));
        }
        if prompt.get("path").is_some() || prompt.get("section").is_some() {
            return Err(KernelError::permission(
                "Arbitrary package reads are not allowed",
            ));
        }
        let instance = self
            .instances
            .get(instance_id)
            .ok_or_else(|| KernelError::permission("The process instance is no longer valid"))?;
        if instance.capability != id
            && self.plugins.canonical_id(&instance.capability)? != self.plugins.canonical_id(id)?
        {
            return Err(KernelError::permission(
                "The prompt does not belong to this instance",
            ));
        }
        if !instance.ready {
            return Err(KernelError::permission("The process is not ready"));
        }
        if !self.visible_instance(caller, instance) {
            return Err(KernelError::permission("The prompt is not authorized"));
        }
        let reason = self.policies.plugin_reason(id).unwrap_or("");
        if !reason.is_empty() {
            return Err(KernelError::permission("The capability is disabled"));
        }
        let package = self.plugins.get(id)?;
        let text = package.tool_prompt()?.unwrap_or_default();
        Ok(json!({"id": id, "instance_id": instance_id, "pid": instance.pid, "prompt": text}))
    }

    pub(crate) fn context_search(&self, caller: &Identity, params: &Value) -> Result<Value> {
        if params.get("view").and_then(Value::as_str) == Some("diagnostic") {
            return self.diagnostic_search(caller, params);
        }
        let pid = params["pid"].as_i64().unwrap_or(caller.pid);
        if caller.role != "admin" && caller.pid != pid {
            return Err(KernelError::permission("The context is not authorized"));
        }
        let instance_id = params["instance_id"]
            .as_str()
            .filter(|value| !value.is_empty());
        if let Some(instance_id) = instance_id
            && caller.role != "admin"
            && caller.instance_id != instance_id
        {
            return Err(KernelError::permission("The context is not authorized"));
        }
        let rows = self.index.search(
            &self.epoch,
            pid,
            instance_id,
            params["task_id"].as_str(),
            params["request_id"].as_str(),
            caller.role == "admin" && params["include_history"].as_bool().unwrap_or(false),
        );
        let rows: Vec<_> = rows
            .into_iter()
            .filter(|row| {
                access::permit_context_lookup(
                    &caller.role,
                    caller.pid,
                    &caller.instance_id,
                    row.pid,
                    &row.instance_id,
                )
                .is_ok()
            })
            .map(|mut row| {
                row.calls.retain(|call| {
                    access::permit_context_lookup(
                        &caller.role,
                        caller.pid,
                        &caller.instance_id,
                        call.pid,
                        &call.instance_id,
                    )
                    .is_ok()
                        || (caller.pid == row.pid && caller.instance_id == row.instance_id)
                });
                row.reads.retain(|item| {
                    access::permit_context_read(
                        &self.pool,
                        &caller.role,
                        caller.pid,
                        &item.resource_id,
                    )
                    .is_ok()
                });
                row
            })
            .collect();
        Ok(crate::file_system::index::group_search(&rows))
    }

    fn diagnostic_search(&self, caller: &Identity, params: &Value) -> Result<Value> {
        if caller.role != "admin" {
            return Err(KernelError::permission(
                "The diagnostic view is not authorized",
            ));
        }
        let request_id = params["request_id"]
            .as_str()
            .or_else(|| params["request"].as_str())
            .filter(|value| !value.is_empty());
        let mut rows = if let Some(request_id) = request_id {
            self.index.find_request(
                &self.epoch,
                request_id,
                params["include_history"].as_bool().unwrap_or(false),
            )
        } else if let Some(pid) = params["pid"].as_i64() {
            self.index.search(
                &self.epoch,
                pid,
                params["instance_id"].as_str(),
                params["task_id"].as_str(),
                None,
                params["include_history"].as_bool().unwrap_or(false),
            )
        } else {
            self.index
                .requests
                .iter()
                .filter(|row| row.kernel_epoch == self.epoch)
                .cloned()
                .collect()
        };
        if let Some(instance) = params["instance_id"].as_str().filter(|v| !v.is_empty()) {
            rows.retain(|row| row.instance_id == instance);
        }
        let mut live = Vec::new();
        for pending in &self.pending {
            if let Some(row) = pending.running() {
                live.push(row);
            }
        }
        for job in self.broker.inflight.values() {
            live.push(json!({
                "request_id": job.parent_request_id,
                "child_request_id": job.child_request_id,
                "instance_id": job.target_instance,
                "pid": job.target.pid,
                "state": "running",
            }));
        }
        let limit = params["limit"].as_u64().unwrap_or(100).min(500) as usize;
        let keyword = params["keyword"]
            .as_str()
            .or_else(|| params["q"].as_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        let mut events = Vec::new();
        let mut missing = Vec::new();
        if let Some(log) = &self.diagnostics
            && let Ok(volumes) = log.volumes()
        {
            for path in volumes {
                match crate::trace::journal::read_range(&path, 0, 256 * 1024, limit) {
                    Ok((found, _, damaged, gone)) => {
                        if gone {
                            missing.push(path.display().to_string());
                        }
                        if damaged {
                            missing.push(format!("{}:damaged", path.display()));
                        }
                        for row in found {
                            if let Some(request_id) = request_id
                                && row.get("request_id").and_then(Value::as_str) != Some(request_id)
                                && row.get("root_request_id").and_then(Value::as_str)
                                    != Some(request_id)
                            {
                                continue;
                            }
                            if !keyword.is_empty()
                                && !serde_json::to_string(&row)
                                    .unwrap_or_default()
                                    .to_ascii_lowercase()
                                    .contains(&keyword)
                            {
                                continue;
                            }
                            events.push(Value::Object(row));
                            if events.len() >= limit {
                                break;
                            }
                        }
                    }
                    Err(_) => missing.push(path.display().to_string()),
                }
            }
        }
        Ok(json!({
            "view": "diagnostic",
            "requests": crate::file_system::index::group_search(&rows),
            "live": live,
            "events": events,
            "missing": missing,
            "status": self.diagnostics.as_ref().map(|log| log.status()),
        }))
    }

    pub(crate) fn context_read(&mut self, caller: &Identity, params: &Value) -> Result<Value> {
        if let Some(record_id) = params["record_id"]
            .as_str()
            .filter(|value| !value.is_empty())
        {
            let result = self.read_canonical(caller, record_id)?;
            if params["revision"]
                .as_str()
                .is_some_and(|v| !v.is_empty() && result["revision"] != v)
            {
                return Err(KernelError::value("The archived version is not available"));
            }
            return Ok(result);
        }
        let mut reference = ContextRef {
            resource_id: params["resource_id"].as_str().unwrap_or("").into(),
            real_record_id: params["real_record_id"].as_str().unwrap_or("").into(),
            version: params["version"].as_u64().unwrap_or(0),
            address: params["address"].as_str().unwrap_or("").into(),
            pid: params["pid"].as_i64().unwrap_or(caller.pid),
            instance_id: params["instance_id"]
                .as_str()
                .unwrap_or(&caller.instance_id)
                .into(),
            task_id: params["task_id"].as_str().unwrap_or("").into(),
            request_id: params["request_id"].as_str().unwrap_or("").into(),
            content: String::new(),
        };
        if reference.resource_id.is_empty() || reference.real_record_id.is_empty() {
            return Err(KernelError::value("The pointer is incomplete"));
        }
        access::permit_context_read(&self.pool, &caller.role, caller.pid, &reference.resource_id)?;
        let revision = params["revision"]
            .as_str()
            .filter(|value| !value.is_empty());
        let archived = if let Some(revision) = revision {
            let row = self
                .index
                .requests
                .iter()
                .rev()
                .find(|r| {
                    r.archive == revision
                        && r.reads.iter().any(|read| {
                            read.resource_id == reference.resource_id
                                && read.real_record_id == reference.real_record_id
                                && (reference.version == 0 || read.version == reference.version)
                        })
                })
                .ok_or_else(|| KernelError::value("The archived version is not available"))?;
            let manifest = self
                .git
                .read_manifest(revision, &row.instance_id, &row.request_id)?;
            if manifest.kernel_epoch != row.kernel_epoch
                || manifest.instance_id != row.instance_id
                || manifest.request_id != row.request_id
            {
                return Err(KernelError::permission("Archive identity mismatch"));
            }
            let stored = manifest
                .reads
                .iter()
                .find(|read| {
                    read.resource_id == reference.resource_id
                        && read.real_record_id == reference.real_record_id
                        && (reference.version == 0 || read.version == reference.version)
                })
                .ok_or_else(|| KernelError::value("Archive reference missing"))?;
            let shown = self.git.read_reference(revision, stored)?;
            let parsed: Value = serde_json::from_str(shown.trim()).unwrap_or(Value::String(shown));
            if parsed["resource_id"] != stored.resource_id
                || parsed["real_record_id"] != stored.real_record_id
                || parsed["version"] != stored.version
                || parsed["content"] != stored.content
            {
                return Err(KernelError::permission("Archive reference mismatch"));
            }
            reference.version = stored.version;
            reference.address = stored.address.clone();
            Some(stored.content.clone())
        } else {
            None
        };
        if caller.role == "admin" {
            return crate::scheduler::access::read_resolved(
                &mut self.pool,
                &reference,
                archived.as_deref(),
            );
        }
        let grants = self.pool.grants_for(caller.pid).unwrap_or(&[]).to_vec();
        let grant = grants
            .iter()
            .find(|g| {
                g.resource_id == reference.resource_id && g.kind == "memory" && g.allows("read")
            })
            .ok_or_else(|| KernelError::permission("No memory access"))?;
        self.verify_grant(caller, &grant.handle, "read")?;
        crate::scheduler::access::read_pointer(
            &mut self.pool,
            &grants,
            &reference,
            archived.as_deref(),
        )
    }

    fn read_canonical(&self, caller: &Identity, record_id: &str) -> Result<Value> {
        let relative = self
            .index
            .messages
            .iter()
            .find(|row| row.id == record_id)
            .map(|row| row.relative.clone());
        let path = if let Some(relative) = relative {
            self.fs_root.join("records").join(relative)
        } else {
            return Err(KernelError::value("The archived version is not available"));
        };
        let record = context::read_stored(&path)?;
        if caller.role != "admin"
            && (caller.instance_id != record.producer.instance_id
                || caller.pid != record.producer.pid
                || record.message.kernel_epoch != self.epoch
                || caller.epoch != self.epoch)
        {
            return Err(KernelError::permission("The context is not authorized"));
        }
        if !record.revision.is_empty() && record.status != "committed" {
            return Err(KernelError::permission("The context is not authorized"));
        }
        let mut message = context::materialize(&self.fs_root, &record.message)?;
        let missing = record.producer.kind == "plugin" && record.producer.capability.is_empty();
        let denied = self
            .policies
            .plugin_reason(&record.producer.capability)
            .is_some();
        if missing || denied {
            let tool_call_id = message
                .result
                .as_ref()
                .and_then(|value| value["tool_call_id"].as_str())
                .unwrap_or("")
                .to_string();
            message.result = Some(if missing {
                json!({"message": "来源缺失，已替换为说明", "tool_call_id": tool_call_id})
            } else {
                crate::resource::access::isolated_body(&tool_call_id)
            });
            message.params = Value::Null;
        }
        Ok(json!({
            "id": record.id,
            "revision": record.revision,
            "message": message,
            "_links": {
                "self": {
                    "method": "context.read",
                    "params": {"record_id": record.id},
                    "href": format!("/context/{}", record.id)
                }
            }
        }))
    }
}
