//! A queued delivery retains its original caller and exact process instance.
use crate::{
    KernelError, Result,
    process::instance::Instance,
    resource::memory::token_meter::estimate_tokens,
    runtime::{KernelRuntime, Reply},
};
use serde_json::{Value, json};

pub(crate) struct Pending {
    pub reply: Reply,
    pub target: Instance,
    pub kind: String,
    pub body: Value,
    pub selector: String,
    pub sender: Option<i64>,
}
impl Pending {
    pub fn running(&self) -> Option<Value> {
        Some(
            json!({"pid":self.target.pid,"instance_id":self.target.instance_id,"request_id":self.reply.id,"state":"waiting","pc":"waiting","text":crate::runtime::jobs::preview(self.body.get("question").unwrap_or(&self.body))}),
        )
    }
}
impl KernelRuntime {
    pub(crate) fn capacity(&self, id: &str) -> usize {
        self.config
            .get(id)
            .map_or(1, |cfg| cfg.scheduling.capacity())
    }
    pub(crate) fn load(&self, id: &str, body: &Value) -> Result<(usize, usize, Option<usize>)> {
        let window = self
            .config
            .get(id)
            .and_then(|c| c.scheduling.context_limit)
            .map(|n| n.get());
        let tokens = estimate_tokens(&body.to_string());
        if window.is_some_and(|n| tokens > n) {
            return Err(KernelError::value("Request exceeds process context limit"));
        }
        let mut claimed = 0;
        let mut occupied = tokens;
        for call in self
            .broker
            .inflight
            .values()
            .filter(|call| call.target_instance == id)
        {
            claimed += 1;
            occupied = occupied.saturating_add(call.tokens);
        }
        Ok((
            claimed.max(usize::from(self.broker.busy.contains(id))),
            occupied,
            window,
        ))
    }
    pub(crate) fn write_target(
        &self,
        target: &Instance,
        body: &Value,
    ) -> Result<Option<std::path::PathBuf>> {
        if !self
            .pool
            .grants_for(target.pid)?
            .iter()
            .any(|g| g.kind == "file" && g.allows("write"))
        {
            return Ok(None);
        }
        self.tool_path(body)
    }
    pub(crate) fn has_room(&self, id: &str, body: &Value) -> Result<bool> {
        // Different writer processes can address the same canonical file. Hold
        // only that file until the active request has acknowledged completion.
        if let Some(target) = self.instances.get(id)
            && let Some(path) = self.write_target(target, body)?
            && self
                .broker
                .inflight
                .values()
                .any(|job| job.write_target.as_ref() == Some(&path))
        {
            return Ok(false);
        }
        let (active, occupied, window) = self.load(id, body)?;
        Ok(active < self.capacity(id) && window.is_none_or(|limit| occupied <= limit))
    }
    pub(crate) fn tool_scope(&self, p: &Instance) -> Result<()> {
        let grants = self.pool.grants_for(p.pid)?;
        if self
            .config
            .get(&p.instance_id)
            .is_none_or(|c| c.grant_count != grants.len())
        {
            return Err(KernelError::permission("Tool authorization changed"));
        }

        for g in grants {
            if g.instance_id != p.instance_id
                || g.generation != p.generation
                || (g.policy_version != 0 && g.policy_version != self.policies.version)
            {
                return Err(KernelError::permission("Stale tool binding"));
            }
            self.pool.authorize(&g.handle, p.pid)?;
        }
        Ok(())
    }
    pub(crate) fn advance_pending(&mut self) -> Result<()> {
        // Process each waiter at most once per pump; keep the other waiters
        // visible to load accounting during retries.
        for _ in 0..self.pending.len() {
            let Some(item) = self.pending.pop_front() else {
                break;
            };
            self.defer_reply = false;
            let Pending {
                reply,
                target,
                kind,
                body,
                selector,
                sender,
            } = item;
            let result = if self.broker.is_cancelled(&reply.id) || self.expired(&reply.id) {
                Err(KernelError::runtime("Cancelled"))
            } else if !self.instances.get(&target.instance_id).is_some_and(|p| {
                p.pid == target.pid && p.generation == target.generation && p.ready
            }) {
                Err(KernelError::runtime("Target exited"))
            } else {
                self.deliver(&reply, target, &kind, body, &selector, sender)
            };
            if !self.defer_reply {
                self.answer_rpc(reply, None, result)?;
            }
        }
        Ok(())
    }
}
