use crate::command::grammar::parser::usage;
use crate::runtime::{KernelRuntime, ModelJob, Reply, rid};
use crate::{
    KernelError, Result,
    communication::identity::Identity,
    file_system::{
        mailbox::{self, Polled},
        message::FileMessage,
    },
    scheduler::model_core::model::ModelCard,
};
use serde_json::{Value, json};
use std::sync::Arc;
impl KernelRuntime {
    pub(crate) fn model_list(&self) -> Result<Value> {
        let mut cards = vec![];
        for package in self.plugins.packages() {
            let id = package.id();
            if !id.starts_with("model.") {
                continue;
            }
            let model = &package.descriptor["model"];
            let mut card = model["card"].clone();
            if !card.is_object() {
                return Err(usage(format!("Model card is missing: {id}")));
            }
            let model_name = card["model"].as_str().unwrap_or("").to_string();
            card["capability"] = json!(id);
            card["ready"] = json!(
                self.secrets
                    .contains_key(card["api_key_env"].as_str().unwrap_or(""))
            );
            card["plugin"] = json!(id);
            card["context_limit"] = json!(crate::runtime::lp::context_limit(model, &model_name));
            card["error"] = package
                .unavailable
                .as_ref()
                .map(|reason| json!(reason))
                .unwrap_or(Value::Null);
            card["base_url"] = json!(card["base_url"].as_str().unwrap_or(""));
            card["changes"] = json!(
                card["parameters"]
                    .as_object()
                    .map(|p| p.keys().cloned().collect::<Vec<_>>())
                    .unwrap_or_default()
            );
            cards.push(card);
        }
        Ok(json!(cards))
    }
    pub(crate) fn install_card(&mut self, id: &str) -> Result<Value> {
        let cfg = &self.config[id];
        let card = cfg
            .card
            .clone()
            .ok_or_else(|| usage("Provider did not resolve a model card"))?;
        let parsed: ModelCard = serde_json::from_value(card.clone())?;
        self.driver.connect(Arc::new(move |method, _| {
            if method == "resolve" {
                Ok(card.clone())
            } else {
                Err(usage("Unsupported model operation"))
            }
        }));
        let info = self
            .cores
            .use_card(&parsed.capability, &cfg.changes, &self.environment)?;
        let previous = std::mem::replace(&mut self.provider, id.to_owned());
        if !previous.is_empty() {
            let _ = self.stop(&self.administrator(), &json!({"instance_id":previous}));
        }
        self.sessions
            .publish("model.configured", id, None, info.clone());
        Ok(info)
    }
    pub(crate) fn model_request(
        &mut self,
        caller: &Identity,
        rpc: Option<Value>,
        body: &Value,
        command: Option<String>,
        parent: Option<&str>,
    ) -> Result<Value> {
        let owner = parent.map(|p| self.execution(caller, p)).transpose()?;
        if self.startups.iter().any(|s| s.model) {
            return Err(usage("model_busy"));
        }
        let target = self.provider.clone();
        if !self.instances.get(&target).is_some_and(|p| p.ready) {
            return Err(usage("model_not_configured: model use <card>"));
        }
        let id = rid();
        let reply = Reply {
            caller: caller.clone(),
            rpc,
            id: command.unwrap_or_else(|| id.clone()),
        };
        self.accept_clock(&reply.id);
        self.accept_clock(&id);

        let mut body = body.clone();
        crate::resource::access::filter_model_input(&mut body, &self.policies.disabled);
        // Source metadata is for local policy enforcement only.
        if self.continuations.contains_key(&reply.id)
            && let Some(messages) = body["messages"].as_array_mut()
        {
            for m in messages {
                if m["role"] == "tool"
                    && let Some(fields) = m.as_object_mut()
                {
                    fields.remove("producer");
                }
            }
        }
        let caller_identity = caller.clone();
        let mut recorded =
            FileMessage::request(Value::String(reply.id.clone()), "model.run", body.clone());
        recorded.request_id = reply.id.clone();
        recorded.producer = Some(crate::file_system::message::Provenance {
            kind: "model".into(),
            capability: target.clone(),
            instance_id: caller.instance_id.clone(),
            pid: caller.pid,
            request_id: reply.id.clone(),
            revision: String::new(),
            policy: "allow".into(),
        });
        if self
            .persist_context(&caller_identity, &mut recorded)
            .is_err()
        {
            return Err(usage("The context commit is pending and was not delivered"));
        }
        let origin = parent.unwrap_or(&reply.id);
        if self.expired(origin) || self.broker.is_cancelled(origin) {
            return Err(usage("Cancelled"));
        }
        self.drive.enqueue(&id, caller.pid, body)?;
        self.queue_clock(&id);
        self.queue_clock(&reply.id);
        self.track_child(origin, &id);
        if let Some(exec) = &owner {
            self.set_task_state(exec, "ask_model");
        }
        self.models.insert(
            id,
            ModelJob {
                answered: false,
                reply,
                owner,
                target,
                posted: false,
            },
        );
        self.defer_reply = true;
        Ok(Value::Null)
    }
    pub(crate) fn drain_model_calls(&mut self) -> Result<()> {
        let dir = mailbox::model_calls_dir(&self.fs_root, &self.epoch);
        for item in mailbox::poll(&dir)? {
            let Polled::Message(name, message) = item else {
                continue;
            };
            mailbox::consume(&dir, &name)?;
            let request_id = if message.request_id.is_empty() {
                message
                    .id
                    .as_ref()
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string()
            } else {
                message.request_id.clone()
            };
            // A duplicate mailbox record must not complete the worker while
            // the first provider call is still running.
            if self.drive.book.core_for(&request_id).is_none()
                || self.models.get(&request_id).is_none_or(|job| job.posted)
            {
                continue;
            }
            if let Err(error) = self.forward_model(&request_id, &message.params) {
                mailbox::complete_model_call(&self.fs_root, &self.epoch, &request_id, Err(error))?;
            }
        }
        Ok(())
    }
    pub(crate) fn forward_model(&mut self, id: &str, params: &Value) -> Result<()> {
        if self.broker.is_cancelled(id) || self.expired(id) {
            return Err(usage("Cancelled"));
        }
        let job = self
            .models
            .get_mut(id)
            .ok_or_else(|| KernelError::permission("Unknown model request"))?;
        if job.posted {
            return Err(usage("Duplicate model request"));
        }
        if job.target != self.provider || !self.instances.get(&job.target).is_some_and(|p| p.ready)
        {
            return Err(usage("Model provider exited"));
        }
        job.posted = true;
        let owner = job.owner.clone();
        let target = job.target.clone();
        self.dispatch_clock(id);
        let payload = json!({"target":target,"method":"model","options":params["options"],"params":params["body"],"request_id":id});
        if let Some(exec) = owner {
            self.set_task_state(&exec, "using_model");
        }
        self.begin_broker(&self.administrator(), &payload, None)?;
        Ok(())
    }
    pub(crate) fn cancel_tree(&mut self, caller: &Identity, id: &str) -> Result<()> {
        if id.is_empty() || (caller.role != "admin" && self.execution(caller, id).is_err()) {
            return Err(KernelError::permission("Cannot cancel this request"));
        }
        let id = self
            .roots
            .get(id)
            .map(String::as_str)
            .unwrap_or(id)
            .to_owned();
        if self.broker.is_cancelled(&id) {
            return Ok(());
        }
        self.deadlines.remove(&id);
        self.broker.cancel(&id);
        self.end_user_wait(&id);
        for (key, root) in &self.roots {
            if root == &id {
                self.broker.cancel(key)
            }
        }
        self.sessions.questions.retain(|_, q| {
            !q.prompt["request_id"]
                .as_str()
                .is_some_and(|key| self.broker.is_cancelled(key))
        });
        // End the user's wait once. Keep the actual jobs and their reservations
        // until their replies (or process exits) acknowledge termination.
        let already_answered = self.commands.contains_key(&id);
        if self.continuations.contains_key(&id) && already_answered {
            self.end_turn(&id, Err(usage("Cancelled")))?;
        } else if let Some((reply, pid, _)) = self.commands.remove(&id) {
            self.questions_by_turn.remove(&id);
            self.snapshots.remove(&id);
            self.answer_rpc(reply, Some(pid), Err(usage("Cancelled")))?;
        }
        if let Some(job) = self
            .models
            .values_mut()
            .find(|j| j.reply.caller.role == "admin" && j.reply.id == id && !j.answered)
        {
            job.answered = true;
            let reply = job.reply.clone();
            if !already_answered {
                self.answer_rpc(reply, None, Err(usage("Cancelled")))?;
            }
        }
        for job in self.broker.inflight.values() {
            if job.parent_request_id != id && self.roots.get(&job.child_request_id) != Some(&id) {
                continue;
            }
            if let Some(target) = self.instances.get(&job.target_instance) {
                let mut notification = FileMessage::request(
                    Value::Null,
                    "kernel.cancel",
                    json!({"request_id":job.child_request_id}),
                );
                notification.id = None;
                mailbox::post(
                    &mailbox::session_dir(&self.fs_root, &self.epoch, &target.connection_id, false),
                    &notification,
                )?;
            }
        }
        Ok(())
    }
}
