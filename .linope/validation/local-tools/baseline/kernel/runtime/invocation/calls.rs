//! Cross-process calls: identity, correlation, routing, and completion.
use crate::command::grammar::parser::usage;
use crate::runtime::{self, KernelRuntime};
use crate::{
    KernelError, Result,
    communication::channel::Channel,
    communication::{broker::Inflight, identity::Identity},
    file_system::{context::SealedContext, gateway, mailbox, message::FileMessage},
    process::instance::Instance,
    resource::lease::random_hex,
    thread::ThreadTable,
    trace::context::ExecutionContext,
};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::time::Instant;

impl KernelRuntime {
    pub(crate) fn finish_inflight(&mut self, child_id: &str, message: &FileMessage) -> Result<()> {
        let Some(job) = self.broker.inflight.remove(child_id) else {
            return Ok(());
        };
        self.reviews.writes.remove(child_id);
        self.broker.end(&job.target_instance);
        if let Some(cfg) = self.config.get_mut(&job.target_instance) {
            let sample = job.started.elapsed().as_millis().max(1) as u64;
            cfg.rtt_ms = if cfg.rtt_ms == 0 {
                sample
            } else {
                (3 * cfg.rtt_ms + sample) / 4
            };
        }
        if let Some(last) = self.managed.get_mut(&job.target_instance) {
            *last = Instant::now();
        }
        let cancelled = self.broker.is_cancelled(&job.parent_request_id)
            || self.broker.is_cancelled(child_id)
            || self.expired(child_id);
        let mut output = message.result.clone().unwrap_or(Value::Null);
        let capability = self
            .instances
            .get(&job.target_instance)
            .map(|instance| instance.capability.clone())
            .unwrap_or_default();
        if self.policies.plugin_reason(&capability).is_some() {
            let tool_call_id = output["tool_call_id"]
                .as_str()
                .or_else(|| output["id"].as_str())
                .unwrap_or("")
                .to_string();
            output = crate::resource::access::isolated_body(&tool_call_id);
        }
        let (mut status, mut result) = if cancelled {
            (
                "cancelled",
                json!({"cancelled": true, "request_id": job.parent_request_id, "stopped": false}),
            )
        } else if let Some(error) = &message.error {
            (
                "failed",
                json!({"completed": false, "request_id": job.parent_request_id, "error": error.message}),
            )
        } else {
            (
                "completed",
                json!({"completed": true, "request_id": job.parent_request_id, "result": output}),
            )
        };
        let intermediate = self.continuations.contains_key(&job.parent_request_id)
            || self.roots.contains_key(&job.parent_request_id);
        // A command can only become successful after its entire turn is durable.
        if status == "completed"
            && !intermediate
            && !self.provides_model_input(&capability)
            && job.caller.pid == 0
            && let Some((_, pid, _)) = self.commands.get(&job.parent_request_id)
            && let Err(error) = self.commit_answer(&job, *pid, &output)
        {
            status = "failed";
            result =
                json!({"completed":false,"request_id":job.parent_request_id,"error":error.message});
        }
        // Only externally addressable calls are replayable. Model and tool
        // dispatches use a fresh internal id for each invocation.
        if intermediate
            || self.models.contains_key(&job.parent_request_id)
            || job
                .target
                .caller
                .as_ref()
                .is_some_and(|c| c.request_id != job.parent_request_id)
        {
            self.broker.owners.remove(&job.parent_request_id);
        } else {
            self.broker.results.insert(
                (
                    job.caller.instance_id.clone(),
                    job.parent_request_id.clone(),
                ),
                result.clone(),
            );
        }
        self.broker.cancelled.remove(child_id);
        self.complete_live(&job.target, status, output);
        if !self.continuations.contains_key(&job.parent_request_id)
            && self.lives.contains_key(&(
                job.caller.instance_id.clone(),
                job.parent_request_id.clone(),
            ))
        {
            self.complete_live(&job.caller, status, result.clone());
        }
        if let Some(table) = self.tasks.get_mut(&job.target.pid) {
            table.retire(&job.target.task_id);
        }
        if let Some(link) = &job.target.caller
            && let Some(task) = self
                .tasks
                .get_mut(&link.pid)
                .and_then(|t| t.get_mut(&link.task_id))
            && task
                .execution
                .as_ref()
                .is_some_and(|e| e.request_id == link.request_id)
        {
            task.move_to("answer", Default::default());
        }
        if self.finish_command(&job, &result)? {
            return Ok(());
        }
        let mut reply = FileMessage::success(job.caller_rpc, result);
        reply.stamp(
            &self.epoch,
            Some(job.caller.pid).filter(|pid| *pid > 0),
            &job.caller.instance_id,
            &job.caller.task_id,
            &job.caller.request_id,
        );
        reply.producer = Some(crate::file_system::message::Provenance {
            kind: "plugin".into(),
            capability: capability.clone(),
            instance_id: job.target.instance_id.clone(),
            pid: job.target.pid,
            request_id: job.child_request_id.clone(),
            revision: String::new(),
            policy: if self.policies.plugin_reason(&capability).is_some() {
                "isolated".into()
            } else {
                "allow".into()
            },
        });
        let caller_identity = Identity {
            connection_id: job.caller_connection.clone(),
            role: "capability".into(),
            instance_id: job.caller.instance_id.clone(),
            pid: job.caller.pid,
            generation: 0,
            epoch: self.epoch.clone(),
        };
        if reply.enters_context() && self.persist_context(&caller_identity, &mut reply).is_err() {
            reply = FileMessage::failure(reply.id, -32000, "Tool result could not be committed");
        }
        mailbox::post(
            &mailbox::session_dir(&self.fs_root, &self.epoch, &job.caller_connection, false),
            &reply,
        )?;
        Ok(())
    }

    fn bind_task(&mut self, context: &crate::trace::context::ExecutionContext) {
        if context.pid <= 0 {
            return;
        }
        self.tasks
            .entry(context.pid)
            .or_insert_with(|| ThreadTable::with_sink(context.pid, self.event_sink.clone()));
        if let Some(table) = self.tasks.get_mut(&context.pid) {
            table.bind_execution(context.clone());
        }
    }

    pub(crate) fn begin_broker(
        &mut self,
        caller: &Identity,
        params: &Value,
        rpc_id: Option<Value>,
    ) -> Result<Value> {
        self.defer_reply = false;
        let (target_id, target) = self.callable_target(caller, params)?;
        self.guard_plugin(&target.capability)?;
        let write_path = if params["method"] == "tool" {
            self.authorize_tool(caller, &target, &params["params"])?
        } else {
            None
        };
        let parent_request = gateway::request_id_for(
            &mut self.broker.owners,
            &caller.instance_id,
            params["request_id"].as_str().unwrap_or(""),
        )?;
        let mut request = FileMessage::request(
            rpc_id
                .clone()
                .unwrap_or(Value::String(parent_request.clone())),
            params["method"].as_str().unwrap_or("tool"),
            params.clone(),
        );
        request.request_id = parent_request.clone();
        request
            .depends_on
            .push(crate::file_system::message::Provenance {
                kind: "plugin".into(),
                capability: target.capability.clone(),
                instance_id: target.instance_id.clone(),
                pid: target.pid,
                request_id: parent_request.clone(),
                revision: String::new(),
                policy: "allow".into(),
            });
        self.accept_clock(&parent_request);
        if self.persist_context(caller, &mut request).is_err() {
            return Err(KernelError::runtime(
                "The context commit is pending and was not delivered",
            ));
        }
        let cached =
            gateway::cached_result(&self.broker.results, &caller.instance_id, &parent_request)
                .cloned();
        if let Some(cached) = cached {
            self.reuse_clock(&parent_request);
            return Ok(cached);
        }
        if target.connection_id.is_empty() {
            return Err(KernelError::runtime("The target is not connected"));
        }
        if self.broker.is_cancelled(&parent_request) {
            return Ok(json!({"cancelled": true, "request_id": parent_request, "stopped": false}));
        }
        if !self.has_room(&target_id, &params["params"])? {
            return Err(KernelError::runtime("Process capacity exhausted"));
        }
        let child_request = format!("req_{}", random_hex(8));
        let (mut parent, mut child) =
            self.call_contexts(caller, &target, &parent_request, &child_request, params);
        if let Some(origin) = params["origin"].as_str() {
            let source = self.execution(caller, origin)?;
            parent.task_id = source.task_id.clone();
            child.caller = Some(source.link());
        }
        if self.capacity(&target_id) == 1 {
            self.broker.begin(&target_id)?;
        }
        let table = self
            .tasks
            .entry(target.pid)
            .or_insert_with(|| ThreadTable::with_sink(target.pid, self.event_sink.clone()));
        child.task_id = table.start_request(params["params"].clone());
        self.bind_task(&child);
        if params["delegate"].as_bool().unwrap_or(false) {
            let _ = self.broker.delegate(
                &caller.instance_id,
                params["handle"].as_str().unwrap_or(""),
                params["operation"].as_str().unwrap_or("read"),
            );
        }
        if let Err(error) = self.route_to_target(&target, &child, &parent, params) {
            self.broker.end(&target_id);
            self.tasks
                .get_mut(&target.pid)
                .unwrap()
                .retire(&child.task_id);
            return Err(error);
        }
        self.record_call(
            caller,
            params,
            &parent,
            &child,
            &parent_request,
            &child_request,
        );
        self.track_child(
            params["origin"].as_str().unwrap_or(&parent_request),
            &child_request,
        );
        self.dispatch_clock(&parent_request);
        self.dispatch_clock(&child_request);
        if let Some(path) = write_path {
            self.reviews.writes.insert(child_request.clone(), path);
        }
        self.broker.inflight.insert(
            child_request.clone(),
            Inflight {
                started: Instant::now(),
                tokens: crate::resource::memory::token_meter::estimate_tokens(
                    &params["params"].to_string(),
                ),
                child_request_id: child_request,
                parent_request_id: parent_request,
                caller_connection: caller.connection_id.clone(),
                caller_rpc: rpc_id,
                caller: parent,
                target: child,
                target_instance: target_id,
            },
        );
        self.defer_reply = true;
        Ok(Value::Null)
    }

    fn callable_target(&self, caller: &Identity, params: &Value) -> Result<(String, Instance)> {
        let target_id = params["target"].as_str().unwrap_or("").to_string();
        let Some(target) = self.instances.get(&target_id).cloned() else {
            return Err(KernelError::new(
                "LookupError",
                "No such capability instance",
            ));
        };
        if caller.role == "model_tool" {
            if !self.model_allows(caller, &target.capability) || params["method"] != "tool" {
                return Err(KernelError::permission("Tool is not authorized"));
            }
        } else if caller.role != "admin" {
            let mine = self.instances.get(&caller.instance_id).ok_or_else(|| {
                KernelError::permission("The sender cannot use the receiver's authorization")
            })?;
            if mine.pid != caller.pid {
                return Err(KernelError::permission(
                    "The sender cannot use the receiver's authorization",
                ));
            }
        }
        Ok((target_id, target))
    }

    fn call_contexts(
        &self,
        caller: &Identity,
        target: &Instance,
        parent_request: &str,
        child_request: &str,
        params: &Value,
    ) -> (
        crate::trace::context::ExecutionContext,
        crate::trace::context::ExecutionContext,
    ) {
        let parent = gateway::execution_for(
            caller.pid,
            &caller.instance_id,
            &caller.pid.to_string(),
            parent_request,
            &self.epoch,
            None,
        );
        let supplied = params.get("caller").and_then(|value| {
            let request_id = value["request_id"].as_str().unwrap_or("");
            if request_id.is_empty() {
                None
            } else {
                Some(crate::trace::context::CallLink {
                    pid: value["pid"].as_i64().unwrap_or(caller.pid),
                    instance_id: value["instance_id"]
                        .as_str()
                        .unwrap_or(&caller.instance_id)
                        .to_string(),
                    task_id: value["task_id"].as_str().unwrap_or("").to_string(),
                    request_id: request_id.to_string(),
                })
            }
        });
        let child = gateway::execution_for(
            target.pid,
            &target.instance_id,
            &target.pid.to_string(),
            child_request,
            &self.epoch,
            Some(supplied.unwrap_or_else(|| parent.link())),
        );
        (parent, child)
    }

    fn route_to_target(
        &self,
        target: &Instance,
        child: &ExecutionContext,
        parent: &crate::trace::context::ExecutionContext,
        params: &Value,
    ) -> Result<String> {
        let mut channel = mailbox::FileChannel {
            root: self.fs_root.clone(),
            epoch: self.epoch.clone(),
            by_pid: BTreeMap::from([(target.pid.to_string(), target.connection_id.clone())]),
        };
        let origin = params["origin"].as_str().unwrap_or(&parent.request_id);
        if self.expired(origin) {
            return Err(usage("Request expired"));
        }
        let body = json!({
            "deadline_ms":self.deadline_ms(origin),
            "method": params["method"].as_str().unwrap_or("tool"),
            "call_id": child.request_id,
            "task_id":child.task_id,
            "options": params.get("options").cloned().unwrap_or(json!({})),
            "params": params.get("params").cloned().unwrap_or(Value::Null),
            "caller": {
                "pid": parent.pid,
                "instance_id": parent.instance_id,
                "task_id": parent.task_id,
                "request_id": parent.request_id,
            },
        });
        channel.send(&target.pid.to_string(), body, &parent.pid.to_string())
    }

    fn record_call(
        &mut self,
        caller: &Identity,
        params: &Value,
        parent: &crate::trace::context::ExecutionContext,
        child: &crate::trace::context::ExecutionContext,
        parent_request: &str,
        child_request: &str,
    ) {
        let call = child.link();
        self.lives
            .entry((caller.instance_id.clone(), parent_request.to_string()))
            .and_modify(|live| live.calls.push(call.clone()))
            .or_insert_with(|| {
                let mut sealed = SealedContext::from_execution(parent, params.clone());
                sealed.calls.push(call);
                sealed
            });
        self.lives
            .entry((child.instance_id.clone(), child_request.to_string()))
            .or_insert_with(|| SealedContext::from_execution(child, params.clone()));
        if let Some(link) = &child.caller
            && !link.request_id.is_empty()
            && link.request_id != parent_request
            && let Some(live) = self
                .lives
                .get_mut(&(link.instance_id.clone(), link.request_id.clone()))
        {
            live.calls.push(child.link());
        }
    }
    pub(crate) fn execution(&self, caller: &Identity, id: &str) -> Result<ExecutionContext> {
        let job = self
            .broker
            .inflight
            .get(id)
            .filter(|j| j.target_instance == caller.instance_id && j.target.pid == caller.pid)
            .ok_or_else(|| usage("Inactive request"))?;
        if self.broker.is_cancelled(id) || self.expired(id) {
            return Err(usage("Cancelled"));
        }
        Ok(job.target.clone())
    }
    pub(crate) fn set_task_state(&mut self, exec: &ExecutionContext, pc: &str) {
        if let Some(task) = self
            .tasks
            .get_mut(&exec.pid)
            .and_then(|t| t.get_mut(&exec.task_id))
            && task
                .execution
                .as_ref()
                .is_some_and(|e| e.request_id == exec.request_id)
        {
            task.move_to(pc, Default::default());
        }
    }
    pub(crate) fn track_child(&mut self, parent: &str, child: &str) {
        let root = self
            .roots
            .get(parent)
            .cloned()
            .unwrap_or_else(|| parent.into());
        self.roots.insert(child.to_owned(), root);
    }
    pub(crate) fn progress(&mut self, caller: &Identity, params: &Value) -> Result<Value> {
        if params["notice"]["kind"].as_str() == Some("diagnostic") || params.get("batch").is_some()
        {
            return self.accept_diagnostic_batch(caller, params);
        }
        let child = params["request_id"].as_str().unwrap_or("");
        let execution = self.execution(caller, child)?;
        let root = self
            .roots
            .get(child)
            .cloned()
            .unwrap_or_else(|| child.into());
        if self.broker.is_cancelled(&root) {
            return Ok(Value::Null);
        }
        let pid = self.commands.get(&root).map(|(_, pid, _)| *pid);
        let data = &params["notice"];
        let kind = match data["kind"].as_str() {
            Some("model.delta") => "model.delta",
            Some("model.reasoning.delta") => "model.reasoning.delta",
            _ => "process.progress",
        };
        self.sessions.publish_context(
            kind,
            &caller.instance_id,
            pid,
            &execution.task_id,
            &root,
            data.clone(),
        );
        Ok(Value::Null)
    }
    fn commit_answer(&mut self, job: &Inflight, pid: i64, out: &Value) -> Result<()> {
        let grants = self.pool.grants_for(pid)?.to_vec();
        let mut trace = job.target.trace_meta();
        trace.request_id = job.parent_request_id.clone();
        let question = self
            .questions_by_turn
            .get(&job.parent_request_id)
            .map_or("", String::as_str);
        crate::scheduler::access::remember_turn_pair(
            &mut self.pool,
            &grants,
            question,
            &runtime::output_text(out),
            trace,
        )
    }
    pub(crate) fn finish_command(&mut self, job: &Inflight, result: &Value) -> Result<bool> {
        let id = &job.parent_request_id;
        self.roots.remove(&job.child_request_id);
        let value = if result["completed"] == true {
            Ok(result["result"].clone())
        } else {
            Err(KernelError::runtime(
                result["error"].as_str().unwrap_or("Cancelled"),
            ))
        };
        if job.caller_rpc.is_none() && self.models.contains_key(id) {
            let mut recorded = match &value {
                Ok(out) => FileMessage::success(Some(Value::String(id.clone())), out.clone()),
                Err(error) => FileMessage::failure(
                    Some(Value::String(id.clone())),
                    -32000,
                    error.message.clone(),
                ),
            };
            recorded.request_id = id.clone();
            recorded.producer = Some(crate::file_system::message::Provenance {
                kind: "model".into(),
                capability: self
                    .instances
                    .get(&job.target_instance)
                    .map(|instance| instance.capability.clone())
                    .unwrap_or_default(),
                instance_id: job.target.instance_id.clone(),
                pid: job.target.pid,
                request_id: id.clone(),
                revision: String::new(),
                policy: "allow".into(),
            });
            let model_caller = Identity {
                connection_id: job.caller_connection.clone(),
                role: "model".into(),
                instance_id: job.caller.instance_id.clone(),
                pid: job.caller.pid,
                generation: 0,
                epoch: self.epoch.clone(),
            };
            if self.persist_context(&model_caller, &mut recorded).is_err() {
                mailbox::complete_model_call(
                    &self.fs_root,
                    &self.epoch,
                    id,
                    Err(usage("Model result could not be committed")),
                )?;
                return Ok(true);
            }
            mailbox::complete_model_call(&self.fs_root, &self.epoch, id, value)?;
            return Ok(true);
        }
        if self.continuations.contains_key(id) {
            self.begin_continuation(job, value)?;
            return Ok(true);
        }
        if let Some((reply, pid, sender)) = self.commands.remove(id) {
            self.snapshots.remove(id);
            self.questions_by_turn.remove(id);
            // The sender's copy is a separate resource, not part of the committed turn.
            if let Ok(out) = &value
                && let Some(other) = sender
                && self
                    .instances
                    .values()
                    .any(|instance| instance.pid == other)
                && let Err(err) = self.remember_turn(other, "other", &runtime::output_text(out))
            {
                self.sessions.publish_context(
                    "memory.copy_failed",
                    "kernel",
                    Some(other),
                    "",
                    id,
                    json!({"error":err.message}),
                );
            }
            self.answer_rpc(reply, Some(pid), value)?;
            if let Some(cfg) = self.config.get_mut(&job.target_instance)
                && cfg.once
                && !self.commands.values().any(|(_, p, _)| *p == pid)
            {
                cfg.expires = Some(Instant::now());
            }
            return Ok(true);
        }
        // A cancelled root may already have been answered while the target drained.
        Ok(job.caller.pid == 0 && self.broker.is_cancelled(id))
    }
}
