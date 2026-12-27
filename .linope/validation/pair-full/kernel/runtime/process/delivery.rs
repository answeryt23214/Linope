use crate::Result;
use crate::command::grammar::parser::usage;
use crate::process::instance::Instance;
use crate::runtime::{KernelRuntime, Reply, output_text};
use serde_json::{Value, json};

impl KernelRuntime {
    pub(crate) fn deliver(
        &mut self,
        reply: &Reply,
        target: Instance,
        kind: &str,
        body: Value,
        selector: &str,
        sender: Option<i64>,
    ) -> Result<Value> {
        if self.services.contains(&target.instance_id) {
            return Err(usage("Cannot send a user message to an internal service"));
        }
        self.guard_plugin(&target.capability)?;
        if reply.caller.role != "admin" {
            if kind != "tool" {
                return Err(usage("Only tool delivery allowed"));
            }
            self.authorize_tool(&reply.caller, &target, &body)?;
        }
        if self.config.contains_key(&target.instance_id) {
            self.tool_scope(&target)?;
        }
        self.accept_clock(&reply.id);
        if !self.has_room(&target.instance_id, &body)? {
            self.queue_clock(&reply.id);
            self.pending
                .push_back(crate::runtime::invocation::routing::Pending::Pinned {
                    reply: reply.clone(),
                    target,
                    kind: kind.into(),
                    body,
                    selector: selector.into(),
                    sender,
                });
            self.defer_reply = true;
            return Ok(Value::Null);
        }
        let grants = self.pool.grants_for(target.pid)?.to_vec();
        let snapshot = if !body["messages"].is_array()
            && let Some(grant) = crate::scheduler::access::memory_grant(&grants)
            && grant.allows("read")
            && self.provides_model_input(&target.capability)
        {
            let page = crate::runtime::resources::memory_operation(
                &mut self.pool,
                grant,
                "read",
                json!({"selector":selector}).as_object().unwrap(),
            )?;
            Some((grant.handle.clone(), selector.to_string(), page))
        } else {
            None
        };
        let value = self.begin_broker(
            &reply.caller,
            &json!({
                "target":target.instance_id, "method":kind, "params":body,
                "options":{
                    "selector":selector,
                    "committed_history":snapshot.is_some(),
                    "with_model":self.continuations.contains_key(&reply.id)
                },
                "request_id":reply.id
            }),
            reply.rpc.clone(),
        )?;
        if value["cancelled"] == true {
            return Err(usage("Cancelled"));
        }
        if self.defer_reply {
            self.commands
                .insert(reply.id.clone(), (reply.clone(), target.pid, sender));
            if self.roots.contains_key(&reply.id) {
                return Ok(value);
            }
            self.sessions.publish_context(
                "turn.started",
                &target.instance_id,
                Some(target.pid),
                "",
                &reply.id,
                json!({"text":body}),
            );
            if let Some(snapshot) = snapshot {
                self.snapshots.insert(reply.id.clone(), snapshot);
            }
            self.questions_by_turn.insert(
                reply.id.clone(),
                output_text(body.get("question").unwrap_or(&body)),
            );
        }
        Ok(value)
    }
    pub(crate) fn remember_turn(&mut self, pid: i64, kind: &str, text: &str) -> Result<()> {
        let grants = self.pool.grants_for(pid)?.to_vec();
        if grants
            .iter()
            .any(|g| g.kind == "memory" && g.allows("append"))
        {
            crate::scheduler::access::remember(&mut self.pool, &grants, kind, text, "")?;
        }
        Ok(())
    }
}
