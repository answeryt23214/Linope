//! Authorized resource operations. Every path still goes through access::decide.
use crate::command::grammar::parser::usage;
use crate::command::process::listen::PromptFile;
use crate::process::instance::Instance;
use crate::runtime::KernelRuntime;
use crate::{
    KernelError, Object, Result,
    communication::identity::Identity,
    environment::{file_io::FileDoor, filesystem::FilesystemView},
    resource::{
        access::{self, Caller, ProcessResourceView},
        policy::RangePolicy,
    },
};
use serde_json::{Value, json};
use std::path::{Path, PathBuf};

impl KernelRuntime {
    pub(crate) fn set_secret(&mut self, params: &Value) -> Result<Value> {
        let name = params["name"]
            .as_str()
            .filter(|value| {
                !value.is_empty() && value.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
            })
            .ok_or_else(|| KernelError::value("Invalid credential name"))?;
        let value = params["value"]
            .as_str()
            .ok_or_else(|| KernelError::value("Missing credential value"))?;
        self.secrets.insert(name.into(), value.into());
        Ok(json!({"saved": true}))
    }

    pub(crate) fn show_policy(&self) -> Value {
        json!({
            "ceiling": self.policies.ceiling,
            "installed": self.policies.installed.as_ref().or(self.policies.independent.as_ref()),
            "provider":self.policies.provider.as_ref().map(|p|&p.id),
            "sandbox_available": self.policies.sandbox_available,
            "version": self.policies.version,
        })
    }

    pub(crate) fn resource_list(&self, caller: &Identity) -> Result<Value> {
        if caller.role == "admin" {
            return Ok(json!({"role": "admin"}));
        }
        let grants = self.pool.grants_for(caller.pid).unwrap_or(&[]);
        Ok(
            ProcessResourceView::from_grants(&caller.instance_id, caller.generation, grants)
                .payload(),
        )
    }

    pub(crate) fn view_for(&self, pid: i64, instance_id: &str) -> Value {
        let generation = self
            .instances
            .get(instance_id)
            .map(|instance| instance.generation)
            .unwrap_or(0);
        let grants = self.pool.grants_for(pid).unwrap_or(&[]);
        ProcessResourceView::from_grants(instance_id, generation, grants).payload()
    }

    pub(crate) fn caller_can(
        &self,
        caller: &Identity,
        kind: &str,
        operation: &str,
    ) -> Result<bool> {
        let grants = self.pool.grants_for(caller.pid).unwrap_or(&[]);
        Ok(access::caller_can(grants, kind, operation))
    }

    pub(crate) fn guard_plugin(&self, capability: &str) -> Result<()> {
        if capability.is_empty() {
            return Ok(());
        }
        if let Some(reason) = self.policies.plugin_reason(capability) {
            return Err(access::plugin_rejected(capability, reason));
        }
        Ok(())
    }

    pub(crate) fn update_page(&self, message: &str) -> Value {
        json!({
            "message": message,
            "_links": {
                "catalog": {"method": "capability.list", "params": {}}
            }
        })
    }

    pub(crate) fn isolate_result(&self, message: &mut crate::file_system::message::FileMessage) {
        let denied = message
            .depends_on
            .iter()
            .chain(message.producer.iter())
            .any(|item| {
                !item.capability.is_empty()
                    && self.policies.plugin_reason(&item.capability).is_some()
            });
        if !denied {
            return;
        }
        let tool_call_id = message
            .result
            .as_ref()
            .and_then(|value| {
                value["tool_call_id"]
                    .as_str()
                    .or_else(|| value["id"].as_str())
            })
            .unwrap_or("")
            .to_string();
        message.result = Some(access::isolated_body(&tool_call_id));
        message.error = None;
    }

    #[cfg(test)]
    pub(crate) fn disable_plugin(&mut self, capability: &str, reason: &str) -> Result<()> {
        self.policies.disable_plugin(capability, reason);
        self.save_denials()
    }

    #[cfg(test)]
    pub(crate) fn save_denials(&self) -> Result<()> {
        let path = self.fs_root.join("policy").join("disabled.json");
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::fs::write(&path, serde_json::to_string(&self.policies.disabled)?)?;
        Ok(())
    }

    fn as_caller(&self, identity: &Identity) -> Caller {
        Caller {
            pid: identity.pid,
            instance_id: identity.instance_id.clone(),
            generation: identity.generation,
            kernel_epoch: self.epoch.clone(),
            policy_version: self.policies.version,
        }
    }

    pub(crate) fn operate(
        &mut self,
        caller: &Identity,
        params: &Value,
        rpc: Option<Value>,
    ) -> Result<Value> {
        self.operate_waiting(caller, params, rpc, Default::default())
    }

    pub(crate) fn operate_waiting(
        &mut self,
        caller: &Identity,
        params: &Value,
        rpc: Option<Value>,
        wait: crate::runtime::invocation::routing::ToolWait,
    ) -> Result<Value> {
        if let Some(capability) = params["capability"].as_str() {
            self.guard_plugin(capability)?;
        }
        let request = params["request_id"].as_str().unwrap_or("");
        if !request.is_empty() && (self.broker.is_cancelled(request) || self.expired(request)) {
            return Err(KernelError::runtime("Cancelled"));
        }
        let handle = params["handle"].as_str().unwrap_or("");
        let operation = params["operation"].as_str().unwrap_or("");
        let arguments = params["arguments"].as_object().cloned().unwrap_or_default();
        let started = std::time::Instant::now();
        let decision = match access::decide(
            &self.pool,
            &self.book,
            &self.epoch,
            &self.as_caller(caller),
            handle,
            operation,
            &arguments,
        ) {
            Ok(decision) => decision,
            Err(error) => {
                self.note_diagnostic(
                    "warn",
                    "kernel",
                    "resource.denied",
                    json!({
                        "pid": caller.pid,
                        "instance_id": caller.instance_id,
                        "request_id": request,
                        "operation": operation,
                        "error": error.message,
                    }),
                );
                return Err(error);
            }
        };
        self.note_diagnostic(
            "debug",
            "kernel",
            "resource.operate",
            json!({
                "pid": caller.pid,
                "instance_id": caller.instance_id,
                "request_id": request,
                "kind": decision.grant.kind,
                "operation": operation,
                "elapsed_ms": started.elapsed().as_millis() as u64,
            }),
        );
        if decision.grant.kind == "file" {
            let raw = arguments.get("path").and_then(Value::as_str).unwrap_or(".");
            let path = crate::environment::mount::from_base(&self.workspace, Path::new(raw))?;
            if self.credential_files.contains(&path)
                || !path_allowed(&self.workspace, &decision.grant, &path)
            {
                return Err(KernelError::permission(
                    "File is outside the authorized paths",
                ));
            }
            if matches!(operation, "write" | "mkdir") {
                if let Some(expected) = self.reviews.writes.get(request) {
                    if expected != &path
                        || !self
                            .broker
                            .inflight
                            .get(request)
                            .is_some_and(|j| j.target_instance == caller.instance_id)
                    {
                        return Err(KernelError::permission(
                            "Write is outside the delegated request",
                        ));
                    }
                } else if self.children.contains_key(&caller.instance_id)
                    || self
                        .broker
                        .inflight
                        .values()
                        .any(|job| job.target_instance == caller.instance_id)
                {
                    return Err(KernelError::permission("No active write request"));
                }
            }
            let identity = decision.grant.identity();
            let root = identity
                .get("root")
                .and_then(Value::as_str)
                .ok_or_else(|| KernelError::permission("Missing authorized root"))?;
            let root = crate::environment::mount::from_base(&self.workspace, Path::new(root))?;
            let ranges = decision
                .grant
                .constraints
                .get("roots")
                .and_then(Value::as_array);
            if !crate::environment::mount::inside(&root, &path)
                || ranges.is_some_and(|roots| {
                    !roots
                        .iter()
                        .filter_map(Value::as_str)
                        .any(|root| crate::environment::mount::inside(Path::new(root), &path))
                })
            {
                return Err(KernelError::permission(
                    "File is outside the authorized root",
                ));
            }
        }
        match decision.grant.kind.as_str() {
            "file" => file_operation(
                &self.files.restricted(&decision.grant.constraints),
                &self.workspace,
                operation,
                &arguments,
            ),
            "memory" => {
                let frozen = self
                    .roots
                    .get(request)
                    .and_then(|root| self.snapshots.get(root));
                let value = if operation == "read"
                    && let Some((bound, selector, page)) = frozen
                {
                    self.execution(caller, request)?;
                    if bound != handle
                        || arguments
                            .get("selector")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            != selector
                    {
                        return Err(KernelError::permission(
                            "History selector changed during execution",
                        ));
                    }
                    page.clone()
                } else {
                    memory_operation(&mut self.pool, &decision.grant, operation, &arguments)?
                };
                if operation == "read" {
                    let target = self.instances[&caller.instance_id].clone();
                    self.publish_expired(&target, std::slice::from_ref(&decision.grant))?;
                    self.note_reads(caller, &decision.grant.resource_id, &value, request);
                }
                Ok(value)
            }
            "secret" => {
                let name = arguments
                    .get("name")
                    .and_then(|value| value.as_str())
                    .unwrap_or("");
                let allowed = decision
                    .grant
                    .constraints
                    .get("names")
                    .and_then(|value| value.as_array())
                    .is_some_and(|names| names.iter().any(|item| item.as_str() == Some(name)));
                if !allowed {
                    return Err(KernelError::permission(
                        "The credential name is not authorized",
                    ));
                }
                let value = self
                    .secrets
                    .get(name)
                    .ok_or_else(|| KernelError::new("LookupError", "No such credential"))?;
                Ok(json!({"name": name, "value": value}))
            }
            "process" if operation == "view" => self.list(caller),
            "process"
                if operation == "stop"
                    && !target_allowed(
                        &decision.grant,
                        arguments
                            .get("instance_id")
                            .and_then(Value::as_str)
                            .unwrap_or(""),
                    ) =>
            {
                Err(KernelError::permission("Wrong process target"))
            }
            "process" if operation == "stop" => self.stop_external(
                caller,
                &json!({
                    "started":arguments.get("started"),"instance_id": arguments
                        .get("instance_id")
                        .and_then(|value| value.as_str())
                        .unwrap_or("")
                }),
            ),
            "terminal" => self.terminal(caller, operation, &json!(arguments)),
            "model" if operation == "call" => {
                self.model_request(caller, rpc, &arguments["body"], None, Some(request))
            }
            "tool" if operation == "call" => self.tool_request(caller, rpc, params, wait),
            "tool" | "model" | "network" => Ok(json!({
                "kind": decision.grant.kind,
                "operation": operation,
                "alias": decision.grant.alias,
            })),
            _ => Err(KernelError::permission("Operation is not authorized")),
        }
    }
}

fn file_operation(
    files: &FilesystemView,
    workspace: &Path,
    operation: &str,
    arguments: &Object,
) -> Result<Value> {
    let door = FileDoor { filesystem: files };
    let path = arguments
        .get("path")
        .and_then(|value| value.as_str())
        .unwrap_or("");
    match operation {
        "read" => Ok(json!({"text": door.read_managed(path, None, workspace)?})),
        "write" => {
            let text = arguments
                .get("text")
                .and_then(|value| value.as_str())
                .unwrap_or("");
            Ok(json!({"path": door.write_managed(path, text, None, workspace)?}))
        }
        "list" => Ok(json!({"entries": door.list_managed(path, None, workspace)?})),
        "stat" => door.stat_managed(path, None, workspace),
        "mkdir" => Ok(json!({"path": door.mkdir_managed(path, None, workspace)?})),
        _ => Err(KernelError::permission("Operation is not authorized")),
    }
}

pub(crate) fn memory_operation(
    pool: &mut crate::resource::pool::ResourcePool,
    grant: &crate::resource::definition::ResourceGrant,
    operation: &str,
    arguments: &crate::Object,
) -> Result<Value> {
    let grants = [grant.clone()];
    match operation {
        "read" => {
            let selector = arguments
                .get("selector")
                .and_then(|value| value.as_str())
                .unwrap_or("");
            let mut page = crate::scheduler::access::memory_contents(pool, &grants, selector)?
                .unwrap_or(json!({}));
            // A history selector restricts previous turns; system memory still requires its own grant.
            if !selector.is_empty() && page["system"] == "" {
                page["system"] = json!(crate::scheduler::access::memory_system(pool, &grants)?);
            }
            Ok(page)
        }
        "append" => {
            let text = arguments
                .get("text")
                .and_then(|value| value.as_str())
                .unwrap_or("");
            let seq = crate::scheduler::access::remember(pool, &grants, "user", text, "asked")?;
            Ok(json!({"seq": seq}))
        }
        "update" | "delete" => Err(crate::KernelError::permission(
            "Operation is not authorized for this memory call",
        )),
        _ => Err(crate::KernelError::permission(
            "Operation is not authorized",
        )),
    }
}

impl KernelRuntime {
    pub(crate) fn publish_expired(
        &mut self,
        target: &Instance,
        grants: &[crate::resource::definition::ResourceGrant],
    ) -> Result<()> {
        for item in crate::scheduler::access::take_expired_sections(&mut self.pool, grants)? {
            self.sessions
                .prompt_expired(&target.instance_id, target.pid, &item.name, &item.until);
        }
        Ok(())
    }
    pub(crate) fn load_prompt(&mut self, target: &Instance, prompt: &PromptFile) -> Result<Value> {
        use crate::{
            environment::file_io::FileDoor,
            resource::{
                access::{Caller, decide},
                policy::RangeResource,
            },
            scheduler::access,
        };
        let grants = self.pool.grants_for(target.pid)?.to_vec();
        let memory = access::prompt_grant(&grants)?;
        let actor = Caller {
            pid: target.pid,
            instance_id: target.instance_id.clone(),
            generation: target.generation,
            kernel_epoch: self.epoch.clone(),
            policy_version: self.policies.version,
        };
        for op in ["read", "append"] {
            decide(
                &self.pool,
                &self.book,
                &self.epoch,
                &actor,
                &memory.handle,
                op,
                &Object::new(),
            )?;
        }
        let request = RangeResource {
            kind: "file".into(),
            alias: "workspace".into(),
            operations: vec!["read".into()],
            share: false,
            constraints: Object::new(),
        };
        let allowed = self.policies.converge(&[request], &self.pool.registry)?;
        if let Some(paths) = allowed[0]
            .constraints
            .get("paths")
            .and_then(Value::as_array)
        {
            let file =
                crate::environment::mount::from_base(&self.workspace, Path::new(&prompt.path))?;
            if !paths.iter().filter_map(Value::as_str).any(|p| {
                crate::environment::mount::from_base(&self.workspace, Path::new(p))
                    .is_ok_and(|f| f == file)
            }) {
                return Err(usage("Prompt path denied"));
            }
        }
        let roots: Vec<_> = allowed[0]
            .constraints
            .get("roots")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(PathBuf::from)
            .collect();
        let (path, text) = FileDoor {
            filesystem: &self.files.restricted(&allowed[0].constraints),
        }
        .read_prompt(
            &prompt.path,
            &self.workspace,
            &roots,
            &self.credential_files,
        )?;
        let name = path
            .strip_prefix(&self.workspace)
            .map_err(|_| KernelError::permission("Outside workspace"))?
            .to_string_lossy()
            .into_owned();
        let until = match prompt.seconds {
            None => String::new(),
            Some(seconds) => chrono::TimeDelta::try_seconds(seconds)
                .and_then(|d| chrono::Utc::now().checked_add_signed(d))
                .filter(|t| chrono::Datelike::year(t) <= 9999)
                .ok_or_else(|| usage("Duration out of range"))?
                .to_rfc3339(),
        };
        access::memory_system(&mut self.pool, &grants)?;
        self.publish_expired(target, &grants)?;
        access::keep_memory_system(
            &mut self.pool,
            &grants,
            &text,
            &name,
            prompt.place,
            prompt.replace,
            &until,
        )?;
        let result = json!({"loaded":true,"pid":target.pid,"name":name,"until":until});
        self.sessions.publish(
            "memory.loaded",
            &target.instance_id,
            Some(target.pid),
            result.clone(),
        );
        Ok(result)
    }
}

use crate::{
    file_system::{mailbox, message::FileMessage},
    process::resource_record::held_from_grant,
    resource::{
        compile::{InstanceStamp, compile_granted},
        policy::{RangeResource, ensure_within, requested_ranges},
    },
    runtime::{Reply, jobs::Resume},
};
impl KernelRuntime {
    pub(crate) fn activate_provider(&mut self, caller: &Identity, raw: &Value) -> Result<()> {
        if !self
            .instances
            .get(&caller.instance_id)
            .is_some_and(|i| i.bootstrap && i.connection_id == caller.connection_id)
            || !raw["subject"].is_null()
            || raw["base_version"] != self.policies.version
        {
            return Err(KernelError::permission("Invalid policy handshake"));
        }
        self.policies.sandbox_available = true;
        if let Err(error) = self.commit_policy(raw, self.policies.mode.clone(), true) {
            self.policies.sandbox_available = false;
            return Err(error);
        }
        self.reviews.retry_after = None;
        Ok(())
    }
    pub(crate) fn commit_policy(
        &mut self,
        raw: &Value,
        mode: Option<String>,
        force: bool,
    ) -> Result<u64> {
        let policy: RangePolicy = serde_json::from_value(raw.clone())?;
        if !self.instances.values().any(|i| i.bootstrap && i.ready) {
            let requested = &self.policies.request_limit().resources;
            if policy.resources.len() != requested.len()
                || policy
                    .resources
                    .iter()
                    .zip(requested)
                    .any(|(row, request)| row.kind != request.kind || row.alias != request.alias)
            {
                return Err(usage("Invalid provider handshake ranges"));
            }
        }
        for row in &policy.resources {
            for op in &row.operations {
                self.pool.registry.validate_operation(&row.kind, op)?;
            }
        }
        let limit = if raw["subject"].is_null()
            && !self.instances.values().any(|i| i.bootstrap && i.ready)
        {
            self.policies.request_limit()
        } else {
            &self.policies.ceiling
        };
        ensure_within(&policy, limit)?;
        if !force
            && self.policies.mode == mode
            && self
                .policies
                .installed
                .as_ref()
                .is_some_and(|p| p.resources == policy.resources && p.id == policy.id)
        {
            return Ok(self.policies.version);
        }
        let version = self.policies.install(policy)?;
        self.note_diagnostic(
            "info",
            "kernel",
            "policy.installed",
            json!({"version":version}),
        );
        self.policies.mode = mode;
        self.invalidate_provider_grants()?;
        let claims = self.reviews.claims.clone();
        for (id, decl) in claims {
            if !decl.resources.is_empty() {
                self.queue_review(
                    None,
                    Resume::Renew(id),
                    vec![(decl.capability.clone(), requested_ranges(&decl))],
                );
            }
        }
        Ok(version)
    }
    pub(crate) fn invalidate_provider_grants(&mut self) -> Result<()> {
        let affected: Vec<_> = self
            .pool
            .all_grants()
            .iter()
            .filter(|(_, rows)| rows.iter().any(|g| g.policy_version != 0))
            .map(|(pid, _)| *pid)
            .collect();
        let stale: Vec<_> = self
            .broker
            .inflight
            .values()
            .filter(|job| affected.contains(&job.caller.pid) || affected.contains(&job.target.pid))
            .map(|job| job.child_request_id.clone())
            .collect();
        for id in stale {
            let _ = self.cancel_tree(&self.administrator(), &id);
            self.broker.cancel(&id);
        }
        for item in &self.pending {
            use crate::runtime::invocation::routing::Pending;
            let (reply, target) = match item {
                Pending::Pinned { reply, target, .. } => (reply, Some(target.pid)),
                Pending::Tool { reply, .. } => (reply, None),
            };
            if affected.contains(&reply.caller.pid) || target.is_some_and(|p| affected.contains(&p))
            {
                self.broker.cancel(&reply.id);
            }
        }
        for pid in affected {
            self.pool.suspend(pid)?;
            self.sync_view(pid)?;
        }
        Ok(())
    }
    fn sync_view(&mut self, pid: i64) -> Result<()> {
        let leases = self.pool.store.active_for(pid);
        let grants = self.pool.grants_for(pid)?;
        if let Some(record) = self.book.records.get_mut(&pid) {
            record.leases = grants
                .iter()
                .filter_map(|g| {
                    leases
                        .iter()
                        .find(|l| l.resource_id == g.resource_id)
                        .map(|l| held_from_grant(g, l))
                })
                .collect();
            record.claims = grants
                .iter()
                .map(|g| {
                    json!({"kind":g.kind,"alias":g.alias,"operations":g.operations})
                        .as_object()
                        .unwrap()
                        .clone()
                })
                .collect();
            if let Some(instance) = self.instances.get(&record.instance_id) {
                if !instance.connection_id.is_empty() {
                    let msg = FileMessage::request(
                        json!(crate::runtime::rid()),
                        "resource.refresh",
                        json!({"version":self.policies.version}),
                    );
                    let _ = mailbox::post(
                        &mailbox::session_dir(
                            &self.fs_root,
                            &self.epoch,
                            &instance.connection_id,
                            false,
                        ),
                        &msg,
                    );
                }
            }
        }
        self.book.save()
    }
    pub(crate) fn change_policy(
        &mut self,
        caller: &Identity,
        message: &FileMessage,
        notice: bool,
    ) -> Result<Value> {
        let params = &message.params;
        if notice
            && !self
                .instances
                .get(&caller.instance_id)
                .is_some_and(|p| p.bootstrap && p.connection_id == caller.connection_id && p.ready)
        {
            return Err(KernelError::permission("Not the active policy provider"));
        }
        if params["base_version"] != self.policies.version {
            return Err(usage("Stale policy version"));
        }
        if self.policies.independent() {
            if notice {
                return Err(usage("No provider"));
            }
            let range: RangePolicy = serde_json::from_value(params.clone())?;
            ensure_within(&range, &self.policies.ceiling)?;
            if !self.instances.is_empty() {
                return Err(usage("Stop instances before replacing independent grants"));
            }
            self.policies.independent = Some(range);
            return Ok(self.show_policy());
        }
        if !self.policies.sandbox_available {
            return Err(usage("Policy unavailable"));
        }
        let change = if notice {
            let id = params["change_id"]
                .as_str()
                .filter(|s| !s.is_empty() && s.len() <= 128)
                .ok_or_else(|| usage("Invalid change identifier"))?;
            if self.reviews.last_change.as_deref() == Some(id) {
                return Ok(json!({"version":self.policies.version}));
            }
            Some(id.to_owned())
        } else {
            None
        };
        let mode = if notice {
            self.policies.mode.clone()
        } else {
            params
                .get("mode")
                .map(|v| serde_json::from_value(v.clone()))
                .transpose()?
                .or(self.policies.mode.clone())
        };
        let requested = if !notice && params.get("resources").is_some() {
            let range: RangePolicy = serde_json::from_value(params.clone())?;
            ensure_within(&range, &self.policies.ceiling)?;
            range
        } else {
            self.policies.request_limit().clone()
        };
        let reply = Reply {
            caller: caller.clone(),
            id: crate::runtime::rid(),
            rpc: message.id.clone(),
        };
        self.queue_review(
            Some(reply),
            Resume::Update(mode, requested.clone(), change),
            vec![(String::new(), requested.resources)],
        );
        Ok(Value::Null)
    }
    // Resolve a concrete instance for a declared process slot. A PID or a
    // capability name is never used as a live stop grant.
    pub(crate) fn request_target(&mut self, caller: &Identity, msg: &FileMessage) -> Result<Value> {
        let params = &msg.params;
        let target = params["instance_id"]
            .as_str()
            .ok_or_else(|| usage("Missing target instance"))?;
        let handle = params["handle"]
            .as_str()
            .ok_or_else(|| usage("Missing process handle"))?;
        let process = self
            .instances
            .get(target)
            .filter(|p| p.ready && !p.bootstrap)
            .ok_or_else(|| usage("Inactive target"))?;
        let grant = access::decide(
            &self.pool,
            &self.book,
            &self.epoch,
            &self.as_caller(caller),
            handle,
            "stop",
            &Object::new(),
        )?
        .grant;
        if grant.kind != "process" || params["operation"] != "stop" {
            return Err(usage("Invalid process request"));
        }
        if target_allowed(&grant, target) {
            return self.resource_list(caller);
        }
        if self.policies.provider.is_none()
            || !self.policies.sandbox_available
            || grant.identity().get("id") != Some(&json!("*"))
            || grant.constraints.contains_key("targets")
        {
            return Err(KernelError::permission("Target outside declared scope"));
        }
        let cap = self.instances[&caller.instance_id].capability.clone();
        let mut constraints = grant.constraints.clone();
        constraints.insert("targets".into(), json!([process.instance_id]));
        let row = RangeResource {
            kind: grant.kind,
            alias: grant.alias,
            share: false,
            operations: vec!["stop".into()],
            constraints,
        };
        let reply = Reply {
            caller: caller.clone(),
            id: crate::runtime::rid(),
            rpc: msg.id.clone(),
        };
        self.queue_review(
            Some(reply),
            Resume::Target {
                handle: handle.into(),
                target: target.into(),
            },
            vec![(cap, vec![row])],
        );
        Ok(Value::Null)
    }
    pub(crate) fn bind_target(
        &mut self,
        caller: &Identity,
        handle: &str,
        target: &str,
        request: &[RangeResource],
    ) -> Result<Value> {
        if !self
            .instances
            .get(target)
            .is_some_and(|p| p.ready && !p.bootstrap)
        {
            return Err(usage("Process exited"));
        }
        let slot = access::decide(
            &self.pool,
            &self.book,
            &self.epoch,
            &self.as_caller(caller),
            handle,
            "stop",
            &Object::new(),
        )?
        .grant;
        let decl = self
            .reviews
            .claims
            .get(&caller.instance_id)
            .ok_or_else(|| usage("Missing declaration"))?;
        let grants = self.launch_grants(&decl.capability, request)?;
        let rows = compile_granted(
            decl,
            caller.pid,
            &grants,
            &InstanceStamp {
                instance_id: caller.instance_id.clone(),
                generation: caller.generation,
                policy_version: self.policies.version,
            },
        )?;
        if rows.len() != 1
            || rows[0].kind != "process"
            || rows[0].alias != slot.alias
            || rows[0].constraints.get("targets") != Some(&json!([target]))
        {
            return Err(KernelError::permission("Target denied"));
        }
        self.pool.revoke(handle)?;
        self.pool.bind(caller.pid, &decl.capability, &rows)?;
        if let Some(claim) = self
            .reviews
            .claims
            .get_mut(&caller.instance_id)
            .and_then(|decl| {
                decl.resources
                    .iter_mut()
                    .find(|c| c.kind == "process" && c.alias == slot.alias)
            })
        {
            claim.constraints.insert("targets".into(), json!([target]));
        }
        self.sync_view(caller.pid)?;
        self.resource_list(caller)
    }
    pub(crate) fn launch_grants(
        &self,
        cap: &str,
        requests: &[RangeResource],
    ) -> Result<Vec<RangeResource>> {
        let granted = self.policies.converge(requests, &self.pool.registry)?;
        let granted = if let Some(limit) = &self.policies.requested {
            self.policies
                .intersect(&granted, &self.pool.registry, limit)?
        } else {
            granted
        };
        if self.policies.provider.is_none() {
            return Ok(granted);
        }
        if let Some(review) = self.reviews.approved.get(cap) {
            return self
                .policies
                .intersect(&granted, &self.pool.registry, review);
        }
        // A replica may only reuse the approved, shared read-only scope of a live primary.
        if let Some(primary) = self
            .tool_instances
            .get(cap)
            .and_then(|id| self.instances.get(id))
        {
            let scope = self.tool_scope(primary)?;
            if !scope.is_empty()
                && scope.iter().all(|g| {
                    g.share_mode == crate::resource::definition::ResourceShareMode::Shared
                        && g.operations
                            .iter()
                            .all(|op| matches!(op.as_str(), "read" | "list" | "stat"))
                })
            {
                let review = RangePolicy {
                    id: cap.into(),
                    version: self.policies.version,
                    resources: scope
                        .iter()
                        .map(|g| RangeResource {
                            kind: g.kind.clone(),
                            alias: g.alias.clone(),
                            operations: g.operations.clone(),
                            constraints: g.constraints.clone(),
                            share: true,
                        })
                        .collect(),
                };
                return self
                    .policies
                    .intersect(&granted, &self.pool.registry, &review);
            }
        }
        Err(usage("Missing process policy review"))
    }

    pub(crate) fn renew_instance(&mut self, id: &str) -> Result<Value> {
        let instance = self
            .instances
            .get(id)
            .cloned()
            .ok_or_else(|| usage("Instance exited"))?;
        let decl = self
            .reviews
            .claims
            .get(id)
            .ok_or_else(|| usage("Process exited"))?;
        let mut granted = Vec::new();
        for request in requested_ranges(decl) {
            if request.kind == "memory" && !request.share {
                continue;
            }
            if let Ok(rows) = self.launch_grants(&instance.capability, &[request]) {
                granted.extend(rows)
            }
        }
        let compiled = compile_granted(
            decl,
            instance.pid,
            &granted,
            &InstanceStamp {
                instance_id: id.into(),
                generation: instance.generation,
                policy_version: self.policies.version,
            },
        )?;
        self.pool
            .bind(instance.pid, &instance.capability, &compiled)?;
        self.sync_view(instance.pid)?;
        self.note_diagnostic(
            "info",
            "kernel",
            "policy.refreshed",
            json!({"version":self.policies.version,"instance":id,"granted":granted.len()}),
        );
        if let Ok(scope) = self.tool_scope(&instance) {
            for cfg in self.config.values_mut() {
                for tool in cfg
                    .tools
                    .values_mut()
                    .filter(|tool| tool.capability == instance.capability)
                {
                    tool.scope = scope.clone();
                }
            }
        }
        Ok(Value::Null)
    }
    pub(crate) fn authorize_tool(
        &self,
        caller: &Identity,
        target: &Instance,
        body: &Value,
    ) -> Result<Option<PathBuf>> {
        let path = body
            .get("file_path")
            .or_else(|| body.get("path"))
            .and_then(Value::as_str)
            .map(|name| crate::environment::mount::from_base(&self.workspace, Path::new(name)))
            .transpose()?;
        if self.model_allows(caller, &target.capability) {
            self.tool_scope(target)?;
            if self.services.contains(&target.instance_id) {
                return Err(KernelError::permission("Internal service"));
            }
            return Ok(path);
        }
        if caller.role == "admin" {
            return Ok(path);
        }
        let name = &target.capability;
        let registered = self
            .config
            .get(&caller.instance_id)
            .is_some_and(|c| c.tools.values().any(|t| &t.capability == name));
        for g in self.pool.grants_for(caller.pid)? {
            if g.kind != "tool" || !g.allows("call") {
                continue;
            }
            let allowed = g.constraints.get("tools").and_then(Value::as_array);
            if !allowed.map_or(
                registered || g.identity().get("id") == Some(&json!(name)),
                |names| names.iter().any(|x| x == name),
            ) {
                continue;
            }
            if g.constraints
                .get("targets")
                .and_then(Value::as_array)
                .is_some_and(|ids| !ids.iter().any(|id| id == &target.instance_id))
            {
                continue;
            }
            if g.constraints.contains_key("paths")
                && !path
                    .as_ref()
                    .is_some_and(|p| path_allowed(&self.workspace, g, p))
            {
                continue;
            }
            if self
                .pool
                .grants_for(target.pid)?
                .iter()
                .any(|r| r.kind == "file" && r.allows("write"))
                && !g.constraints.contains_key("paths")
            {
                continue;
            }
            access::decide(
                &self.pool,
                &self.book,
                &self.epoch,
                &self.as_caller(caller),
                &g.handle,
                "call",
                &Object::new(),
            )?;
            return Ok(path);
        }
        Err(KernelError::permission(
            "Tool target or path is not authorized",
        ))
    }
    pub(crate) fn require_target(&self, caller: &Identity, op: &str, target: &str) -> Result<()> {
        if caller.role == "admin" || (op == "start" && self.model_allows(caller, target)) {
            return Ok(());
        }
        let grants = self.pool.grants_for(caller.pid)?;
        for grant in grants
            .iter()
            .filter(|g| g.kind == "process" && g.allows(op))
        {
            if !target_allowed(grant, target) {
                continue;
            }
            access::decide(
                &self.pool,
                &self.book,
                &self.epoch,
                &self.as_caller(caller),
                &grant.handle,
                op,
                &Object::new(),
            )?;
            return Ok(());
        }
        Err(KernelError::permission("Process target is not authorized"))
    }
}

fn target_allowed(grant: &crate::resource::definition::ResourceGrant, target: &str) -> bool {
    let explicit = grant.constraints.get("targets").and_then(Value::as_array);
    let id = grant.identity();
    let bound = id.get("id").and_then(Value::as_str).unwrap_or("");
    !target.is_empty()
        && (bound == target || bound == "*" && explicit.is_some())
        && explicit.is_none_or(|ids| ids.iter().any(|v| v == target))
}

fn path_allowed(
    workspace: &Path,
    grant: &crate::resource::definition::ResourceGrant,
    path: &Path,
) -> bool {
    grant
        .constraints
        .get("paths")
        .and_then(Value::as_array)
        .is_none_or(|paths| {
            paths.iter().filter_map(Value::as_str).any(|value| {
                crate::environment::mount::from_base(workspace, Path::new(value))
                    .is_ok_and(|p| p == path)
            })
        })
}
