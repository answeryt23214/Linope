use crate::command::grammar::parser::usage;
use crate::runtime::{KernelRuntime, Reply};
use crate::{
    Result,
    file_system::{mailbox, message::FileMessage},
};
use serde_json::{Value, json};

use std::time::Instant;

impl KernelRuntime {
    pub(crate) fn deadline(&self, id: &str) -> Option<Instant> {
        self.deadlines
            .get(self.roots.get(id).map_or(id, String::as_str))
            .copied()
    }
    pub(crate) fn expired(&self, id: &str) -> bool {
        self.deadline(id).is_some_and(|end| end <= Instant::now())
    }
    pub(crate) fn deadline_ms(&self, id: &str) -> Option<i64> {
        self.deadline(id).map(|end| {
            chrono::Utc::now().timestamp_millis()
                + end.saturating_duration_since(Instant::now()).as_millis() as i64
        })
    }
    pub(crate) fn command_event(&mut self, reply: &Reply, pid: Option<i64>, value: &Result<Value>) {
        self.deadlines.remove(&reply.id);
        let (kind, data) = match value {
            Ok(v) => ("command.completed", json!({"result":v,"value":v})),
            Err(error) => ("command.failed", json!({"error":error.message})),
        };
        self.sessions
            .publish_context(kind, "kernel", pid, "", &reply.id, data);
    }
    pub(crate) fn answer_rpc(
        &mut self,
        reply: Reply,
        pid: Option<i64>,
        value: Result<Value>,
    ) -> Result<()> {
        if let Some(root) = self.roots.get(&reply.id).cloned()
            && (self.continuations.contains_key(&root) || self.broker.is_cancelled(&root))
            && reply.caller.role == "model_tool"
        {
            self.roots.remove(&reply.id);
            self.record_tool_result(&root, &reply.id, value);
            return Ok(());
        }
        if reply.caller.role == "admin" {
            self.continuations.remove(&reply.id);
            self.command_event(&reply, pid, &value);
        } else if let Some((_, result)) = self.reviews.submissions.get_mut(&reply.id) {
            *result = Some(value.clone());
            self.deadlines.remove(&reply.id);
        }
        if !self
            .sessions
            .sessions
            .contains_key(&reply.caller.connection_id)
        {
            return Ok(());
        }
        let msg = match value {
            Ok(v) => FileMessage::success(reply.rpc, v),
            Err(error) => FileMessage::failure(reply.rpc, -32000, error.message),
        };
        mailbox::post(
            &mailbox::session_dir(
                &self.fs_root,
                &self.epoch,
                &reply.caller.connection_id,
                false,
            ),
            &msg,
        )?;
        Ok(())
    }

    pub(crate) fn advance_jobs(&mut self) -> Result<()> {
        let expired: Vec<_> = self
            .deadlines
            .iter()
            .filter(|(_, end)| **end <= Instant::now())
            .map(|(k, _)| k.clone())
            .collect();
        for id in expired {
            self.cancel_tree(&self.administrator(), &id)?;
        }
        let mut dead = vec![];
        for (id, child) in &mut self.children {
            if child.try_wait()?.is_some()
                || self
                    .config
                    .get(id)
                    .and_then(|c| c.expires)
                    .is_some_and(|t| t <= Instant::now())
            {
                dead.push(id.clone());
            }
        }
        for id in dead {
            self.stop(&self.administrator(), &json!({"instance_id":id}))?;
        }
        self.advance_reviews()?;
        let mut failed_dependencies = std::collections::BTreeSet::new();
        for s in std::mem::take(&mut self.startups) {
            let mut all = s.ids.iter().chain(&s.dependencies);
            let ready = all
                .clone()
                .all(|id| self.instances.get(id).is_some_and(|p| p.ready));
            let value = if all.any(|id| !self.instances.contains_key(id))
                || (!ready && s.since.elapsed().as_secs() > 20)
            {
                let missing = s
                    .ids
                    .iter()
                    .chain(&s.dependencies)
                    .filter(|id| self.instances.get(*id).is_none_or(|p| !p.ready))
                    .map(|id| {
                        self.instances
                            .get(id)
                            .map_or(id.as_str(), |p| p.capability.as_str())
                    })
                    .collect::<Vec<_>>()
                    .join(", ");
                Err(usage(format!(
                    "Capability exited or did not become ready: {missing}"
                )))
            } else if !ready {
                self.startups.push(s);
                continue;
            } else if s.model {
                self.install_card(&s.ids[0])
            } else {
                let rows: Vec<_> = s
                    .ids
                    .iter()
                    .map(|id| {
                        let i = &self.instances[id];
                        json!({"pid":i.pid,"capability":i.capability,"instance_id":id})
                    })
                    .collect();
                Ok(json!({"processes":rows}))
            };
            if value.is_err() {
                failed_dependencies.extend(s.dependencies);
                for id in &s.ids {
                    let _ = self.stop(&self.administrator(), &json!({"instance_id":id}));
                }
            } else {
                // Successful startup makes these dependencies resident.
                for id in &s.dependencies {
                    self.managed.remove(id);
                }
            }
            self.answer_rpc(s.reply, None, value)?;
        }
        for id in failed_dependencies {
            if self.managed.contains_key(&id)
                && !self.referenced(&id)
                && self.instances.get(&id).is_some_and(|p| {
                    !self.config.values().any(|cfg| {
                        cfg.tools
                            .values()
                            .any(|tool| tool.capability == p.capability)
                    })
                })
            {
                self.stop(&self.administrator(), &json!({"instance_id":id}))?;
            }
        }
        self.advance_pending()?;
        let mut done = Vec::new();
        for (id, job) in &self.models {
            let error = if self.broker.is_cancelled(id) {
                "Cancelled"
            } else if !self.instances.contains_key(&job.target) {
                "Model provider exited"
            } else {
                continue;
            };
            if self.drive.withdraw(id) {
                done.push((id.clone(), Err(usage(error))));
            }
        }
        let limit = self.capacity(&self.provider);
        done.extend(
            self.drive
                .step_limited(limit)
                .into_iter()
                .map(|c| (c.request_id, c.result)),
        );
        for (id, mut value) in done {
            let expired = self.expired(&id);
            self.roots.remove(&id);
            let Some(job) = self.models.remove(&id) else {
                continue;
            };
            if self.broker.cancelled.remove(&id) || expired {
                value = Err(usage("Cancelled"));
            }
            self.broker.owners.remove(&id);
            if let Some(exec) = &job.owner {
                self.set_task_state(exec, "answer");
            }
            if !job.answered {
                if self.continuations.contains_key(&job.reply.id) {
                    self.accept_model_turn(&job.reply.id, value)?;
                } else {
                    self.answer_rpc(job.reply, None, value)?;
                }
            }
        }
        self.resume_ready_turns()
    }
}

// Review requests use the existing authenticated session. Only the request that
// needs a decision waits. No plugin code runs inside the kernel.
use crate::{
    command::grammar::dispatch::Command,
    process::declaration::ProcessDeclaration,
    resource::policy::{RangePolicy, RangeResource, ensure_within},
};
use std::{
    collections::{BTreeMap, VecDeque},
    path::PathBuf,
};
pub(crate) enum Resume {
    Start(Command),
    Launch(Value),
    Update(Option<String>, RangePolicy, Option<String>),
    Renew(String),
    Target { handle: String, target: String },
}
struct ReviewJob {
    reply: Option<Reply>,
    action: Resume,
    version: u64,
    pending: VecDeque<(String, Vec<RangeResource>)>,
    approved: BTreeMap<String, RangePolicy>,
    since: Instant,
}
#[derive(Default)]
pub(crate) struct Reviews {
    pub submissions: BTreeMap<String, ([u8; 32], Option<Result<Value>>)>,
    pub claims: BTreeMap<String, ProcessDeclaration>,
    queue: VecDeque<ReviewJob>,
    active: Option<(String, String, ReviewJob)>,
    pub approved: BTreeMap<String, RangePolicy>,
    pub writes: BTreeMap<String, PathBuf>,
    pub last_change: Option<String>,
    pub retry_after: Option<Instant>,
}

impl KernelRuntime {
    pub(crate) fn suspend_provider(&mut self) -> Result<()> {
        self.policies.sandbox_available = false;
        self.reviews.last_change = None;
        self.reviews.retry_after = Some(Instant::now() + std::time::Duration::from_secs(1));
        if let Some((_, _, job)) = self.reviews.active.take() {
            self.reviews.queue.push_front(job)
        }
        while let Some(job) = self.reviews.queue.pop_front() {
            if let Some(reply) = job.reply {
                self.answer_rpc(reply, None, Err(usage("Policy provider exited")))?;
            }
        }
        self.invalidate_provider_grants()
    }

    pub(crate) fn queue_review(
        &mut self,
        reply: Option<Reply>,
        action: Resume,
        pending: Vec<(String, Vec<RangeResource>)>,
    ) {
        let deferred = reply.is_some();
        self.reviews.queue.push_back(ReviewJob {
            reply,
            action,
            // A first launch waits in this same queue for the initial handshake.
            version: self.policies.version.max(1),
            pending: pending.into(),
            approved: Default::default(),
            since: Instant::now(),
        });
        self.defer_reply = deferred;
    }

    pub(crate) fn advance_reviews(&mut self) -> Result<()> {
        if let Some(at) = self.reviews.retry_after
            && Instant::now() >= at
            && !self.stopping
            && !self.instances.values().any(|i| i.bootstrap)
        {
            self.reviews.retry_after = Some(Instant::now() + std::time::Duration::from_secs(5));
            if let Some(provider) = self.policies.provider.clone() {
                let _ = self.launch_declared(&provider.id, Default::default(), true);
            }
        }
        if self
            .reviews
            .active
            .as_ref()
            .is_some_and(|(_, _, j)| j.since.elapsed().as_secs() > 15)
        {
            let (_, _, job) = self.reviews.active.take().unwrap();
            self.fail_review(job, "Policy review timeout")?;
        }
        if self.reviews.active.is_some() {
            return Ok(());
        }
        if self.policies.version == 0
            && self.instances.values().any(|i| i.bootstrap)
            && self
                .reviews
                .queue
                .front()
                .is_some_and(|job| job.since.elapsed().as_secs() <= 15)
        {
            return Ok(());
        }
        while let Some(job) = self.reviews.queue.pop_front() {
            if job.version != self.policies.version
                || job.since.elapsed().as_secs() > 15
                || !self.policies.sandbox_available
            {
                self.fail_review(job, "Expired policy review")?;
                continue;
            }
            let Some(provider) = self.instances.values().find(|i| i.bootstrap && i.ready) else {
                self.fail_review(job, "Provider unavailable")?;
                continue;
            };
            let (cap, request) = job.pending.front().unwrap();
            let subject = review_subject(&job, cap);
            let mode = match &job.action {
                Resume::Update(mode, _, _) => mode,
                _ => &self.policies.mode,
            };
            let id = crate::runtime::rid();
            let change = match &job.action {
                Resume::Update(_, _, change) => change.as_deref(),
                _ => None,
            };
            let body = json!({"change_id":change,"subject":subject,"request":request,"mode":mode,"base_version":job.version,
                "workspace":self.workspace,"ceiling":self.policies.ceiling});
            let msg = FileMessage::request(
                json!(id),
                "resolve",
                json!({"call_id":id,"task_id":id,"method":"resolve","params":body}),
            );
            if mailbox::post(
                &mailbox::session_dir(&self.fs_root, &self.epoch, &provider.connection_id, false),
                &msg,
            )
            .is_err()
            {
                self.fail_review(job, "Policy delivery failed")?;
                continue;
            }
            self.reviews.active = Some((id, provider.connection_id.clone(), job));
            break;
        }
        Ok(())
    }
    fn fail_review(&mut self, job: ReviewJob, reason: &str) -> Result<()> {
        self.note_diagnostic(
            "warn",
            "kernel",
            "policy.denied",
            json!({"version":job.version,"reason":reason}),
        );
        if let Some(reply) = job.reply {
            self.answer_rpc(reply, None, Err(usage(reason)))?;
        }
        Ok(())
    }
    pub(crate) fn accept_review(
        &mut self,
        connection: &str,
        message: &FileMessage,
    ) -> Result<bool> {
        let Some((id, owner, _)) = &self.reviews.active else {
            return Ok(false);
        };
        if connection != owner || message.id.as_ref().and_then(Value::as_str) != Some(id) {
            return Ok(false);
        }
        let (_, _, mut job) = self.reviews.active.take().unwrap();
        let (cap, requested) = job.pending.pop_front().unwrap();
        let raw = message.result.as_ref().unwrap_or(&Value::Null);
        let checked = (|| -> Result<RangePolicy> {
            if message.error.is_some()
                || job.version != self.policies.version
                || raw["base_version"] != job.version
                || raw["subject"] != review_subject(&job, &cap)
                || job.since.elapsed().as_secs() > 15
            {
                return Err(usage("Invalid or outdated policy response"));
            }
            let policy: RangePolicy = serde_json::from_value(raw.clone())?;
            if policy.resources.len() != requested.len() {
                return Err(usage("Incomplete policy response"));
            }
            for (row, request) in policy.resources.iter().zip(&requested) {
                if row.kind != request.kind
                    || row.alias != request.alias
                    || row.share && !request.share
                    || row
                        .operations
                        .iter()
                        .any(|op| !request.operations.contains(op))
                {
                    return Err(usage("Provider exceeded requested permissions"));
                }
            }
            ensure_within(&policy, &self.policies.ceiling)?;
            for (row, wanted) in policy.resources.iter().zip(&requested) {
                for key in ["targets", "tools", "paths", "names"] {
                    if let Some(allow) = wanted.constraints.get(key).and_then(Value::as_array)
                        && !row
                            .constraints
                            .get(key)
                            .and_then(Value::as_array)
                            .is_some_and(|values| values.iter().all(|v| allow.contains(v)))
                    {
                        return Err(usage("Provider dropped or expanded a requested constraint"));
                    }
                }
            }
            if let Resume::Update(_, limit, _) = &job.action {
                ensure_within(&policy, limit)?;
            }
            Ok(policy)
        })();
        let decision = match checked {
            Ok(policy) => policy,
            Err(err) => {
                self.fail_review(job, &err.message)?;
                return Ok(true);
            }
        };
        job.approved.insert(cap, decision);
        if !job.pending.is_empty() {
            self.reviews.queue.push_front(job);
            return Ok(true);
        }
        if let Some(reply) = &job.reply
            && !matches!(reply.caller.role.as_str(), "admin" | "model_tool")
            && !self
                .instances
                .get(&reply.caller.instance_id)
                .is_some_and(|i| i.connection_id == reply.caller.connection_id)
        {
            return Ok(true);
        }
        if let Some(reply) = &job.reply
            && (self.broker.is_cancelled(&reply.id) || self.expired(&reply.id))
        {
            self.answer_rpc(reply.clone(), None, Err(usage("Cancelled")))?;
            return Ok(true);
        }
        self.reviews.approved = job.approved;
        self.defer_reply = false;
        let result = match job.action {
            Resume::Start(command) => self.invoke(job.reply.as_ref().unwrap(), &command),
            Resume::Launch(params) => self.launch_process(&params),
            Resume::Update(mode, limit, change) => self
                .commit_policy(raw, mode, change.is_some())
                .map(|version| {
                    self.reviews.last_change = change;
                    self.policies.requested = Some(limit);
                    json!({"version":version})
                }),
            Resume::Renew(id) => self.renew_instance(&id),
            Resume::Target { handle, target } => self.bind_target(
                &job.reply.as_ref().unwrap().caller,
                &handle,
                &target,
                &requested,
            ),
        };
        self.reviews.approved.clear();
        if let Err(err) = &result {
            self.note_diagnostic(
                "warn",
                "kernel",
                "policy.denied",
                json!({"version":job.version,"reason":err.message}),
            );
        }
        if let Some(reply) = job.reply
            && !self.defer_reply
        {
            self.answer_rpc(reply, None, result)?;
        }
        self.defer_reply = false;
        Ok(true)
    }
}
fn review_subject(job: &ReviewJob, cap: &str) -> Value {
    if cap.is_empty() {
        return Value::Null;
    }
    let mut subject = json!({"capability":cap});
    if let Resume::Target { .. } = &job.action
        && let Some(r) = &job.reply
    {
        subject["instance_id"] = json!(r.caller.instance_id);
    }
    if let Resume::Renew(id) = &job.action {
        subject["instance_id"] = json!(id);
    }
    if let Some(reply) = &job.reply {
        subject["caller"] = json!(reply.caller.instance_id);
    }
    subject
}
