//! Snapshot, event, and question payloads for the current caller.
use crate::runtime::KernelRuntime;
use crate::{
    KernelError, Result,
    communication::{identity::Identity, session::ResultEvents},
};
use serde_json::{Value, json};

impl KernelRuntime {
    pub(crate) fn snapshot(&mut self, caller: &Identity) -> Result<Value> {
        let mut history = serde_json::Map::new();
        if caller.role == "admin" {
            let ids: Vec<_> = self
                .instances
                .values()
                .filter(|instance| instance.ready && !self.services.contains(&instance.instance_id))
                .cloned()
                .collect();
            for target in ids {
                let pid = target.pid;
                let grants = self.pool.grants_for(pid)?.to_vec();
                if let Some(mut page) =
                    crate::scheduler::access::memory_contents(&mut self.pool, &grants, "")?
                {
                    self.publish_expired(&target, &grants)?;
                    let mut rows = page["items"]
                        .take()
                        .as_array_mut()
                        .map(std::mem::take)
                        .unwrap_or_default();
                    rows.retain(|row| matches!(row["kind"].as_str(), Some("user" | "model")));
                    rows.drain(..rows.len().saturating_sub(64));
                    for row in &mut rows {
                        row["content"] = crate::runtime::jobs::preview(&row["content"]);
                    }
                    history.insert(pid.to_string(), json!({"items":rows,"seq":page["seq"]}));
                }
            }
        }
        // Running rows now include uncommitted user text. They belong to
        // the administrative reconnect snapshot, not other capabilities.
        let running = if caller.role == "admin" {
            self.running()
        } else {
            json!([])
        };
        Ok(json!({
            "seq": self.sessions.seq,
            "epoch": self.epoch,
            "processes": self.list(caller)?,
            "resources": self.resource_list(caller)?,
            "questions": self.sessions.visible_questions(&caller.role, &caller.instance_id),
            "model": self.cores.info(),
            "running": running,
            "history": history,
            "workspace": self.workspace,
        }))
    }

    pub(crate) fn events(&self, caller: &Identity, seq: u64) -> Result<Value> {
        let visible = |event: &crate::communication::session::StoredEvent| {
            caller.role == "admin" || event.instance_id == caller.instance_id
        };
        match self.sessions.since(seq, visible) {
            ResultEvents::NeedSnapshot => Ok(json!({"need_snapshot": true})),
            ResultEvents::Events(events) => Ok(json!({"events": events})),
        }
    }

    pub(crate) fn ask(&mut self, caller: &Identity, params: &Value) -> Value {
        let id = self.sessions.ask(&caller.instance_id, params.clone());
        self.sessions.publish(
            "question",
            &caller.instance_id,
            Some(caller.pid).filter(|pid| *pid > 0),
            json!({"id": id, "prompt": params}),
        );
        json!({"id": id})
    }

    pub(crate) fn poll_answer(&self, caller: &Identity, params: &Value) -> Value {
        let id = params["id"].as_str().unwrap_or("");
        let answer = self
            .sessions
            .visible_answer(id, &caller.role, &caller.instance_id);
        json!({
            "ready": answer.as_ref().and_then(|item| item.as_ref()).is_some(),
            "value": answer.and_then(|item| item),
        })
    }

    pub(crate) fn answer(&mut self, caller: &Identity, params: &Value) -> Result<Value> {
        let id = params["id"].as_str().unwrap_or("");
        let owner = if caller.role == "admin" {
            ""
        } else {
            caller.instance_id.as_str()
        };
        self.sessions
            .answer(id, owner, params["value"].clone())
            .map_err(KernelError::permission)?;
        self.sessions
            .publish("question.answered", owner, None, json!({"id": id}));
        Ok(json!({"answered": id}))
    }
}
