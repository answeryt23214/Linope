use crate::command::grammar::parser::usage;
use crate::runtime::kernel::ModelDispatch;
use crate::runtime::{KernelRuntime, ModelJob, Reply, rid};
use crate::{
    KernelError, Result, communication::identity::Identity, file_system::message::FileMessage,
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
        let owner = parent
            .map(|p| self.execution(caller, p))
            .transpose()?
            .or_else(|| {
                command
                    .as_ref()
                    .and_then(|id| self.continuations.get(id))?
                    .owner
                    .clone()
            });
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
        self.persist_context(&caller_identity, &mut recorded);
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
                completion: ModelDispatch::Queued,
            },
        );
        self.defer_reply = true;
        Ok(Value::Null)
    }
    pub(crate) fn drain_model_calls(&mut self) -> Result<()> {
        while let Ok(call) = self.model_calls.try_recv() {
            self.submit_model_call(call);
        }
        Ok(())
    }
    pub(crate) fn submit_model_call(
        &mut self,
        call: crate::scheduler::model_core::provider::Request,
    ) {
        let id = &call.id;
        if self.drive.book.core_for(id).is_none()
            || self
                .models
                .get(id)
                .is_none_or(|job| !matches!(job.completion, ModelDispatch::Queued))
        {
            let _ = call
                .reply
                .send(Err(usage("Inactive or duplicate model request")));
            return;
        }
        self.models.get_mut(id).unwrap().completion = ModelDispatch::Sent(call.reply);
        if let Err(error) = self.forward_model(id, &call.params) {
            self.complete_model(id, Err(error));
        }
    }
    pub(crate) fn complete_model(&mut self, id: &str, result: Result<Value>) {
        if let Some(job) = self.models.get_mut(id)
            && let ModelDispatch::Sent(tx) =
                std::mem::replace(&mut job.completion, ModelDispatch::Completed)
        {
            let _ = tx.send(result);
        }
    }
    fn forward_model(&mut self, id: &str, params: &Value) -> Result<()> {
        if self.broker.is_cancelled(id) || self.expired(id) {
            return Err(usage("Cancelled"));
        }
        if let Some(job) = self.models.get(id)
            && self.continuations.contains_key(&job.reply.id)
        {
            self.turn_identity(&job.reply.id)?;
        }
        let job = self
            .models
            .get_mut(id)
            .ok_or_else(|| KernelError::permission("Unknown model request"))?;
        if job.target != self.provider || !self.instances.get(&job.target).is_some_and(|p| p.ready)
        {
            return Err(usage("Model provider exited"));
        }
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
            .find(|j| j.reply.id == id && !j.answered)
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
                let _ = self.transport.post(&target.connection_id, notification);
            }
        }
        Ok(())
    }
}
