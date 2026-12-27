use crate::Result;
use crate::command::grammar::parser::usage;
use crate::process::instance::Instance;
use crate::runtime::{KernelRuntime, Reply, output_text};
use serde_json::{Value, json};

/// Only version pointers are frozen. A grant is checked again at each read.
pub(crate) struct Snapshot {
    pub handle: String,
    pub selector: String,
    pub resource: String,
    pub rows: Vec<(String, u64, String, String)>,
    system_version: Option<u64>,
    turns: std::collections::BTreeSet<String>,
}
impl Snapshot {
    /// Resolve the normal process selector against the addresses frozen for this turn.
    pub(crate) fn selected_text(
        &self,
        memory: &mut crate::resource::memory::runtime::MemoryRuntime,
        selected: &[crate::scheduler::memory_space::Selector],
        version: Option<u64>,
    ) -> Result<String> {
        use crate::scheduler::memory_space::outside;
        let [target] = selected else {
            return Err(outside());
        };
        let (Some(first), Some(last)) = (target.start, target.end) else {
            return Err(outside());
        };
        if target.class_name == "system" || last - first >= self.rows.len() {
            return Err(outside());
        }
        let prefix = match &target.scope {
            Some(scope) => format!("{scope}/{}/", target.class_name),
            None => format!("{}/", target.class_name),
        };
        let mut rows = self.rows.iter();
        let mut content = String::new();
        for index in first..=last {
            let wanted = format!("{prefix}{index}");
            let (real, pinned, ..) = rows
                .find(|(_, _, address, _)| *address == wanted)
                .ok_or_else(outside)?;
            if version.is_some_and(|v| v != *pinned) {
                return Err(usage("Context version mismatch"));
            }
            if index != first {
                content.push('\n');
            }
            content.push_str(&memory.pinned(&self.resource, real, *pinned)?.content);
        }
        Ok(content)
    }

    pub fn read(
        &self,
        memory: &mut crate::resource::memory::runtime::MemoryRuntime,
        link_pid: Option<i64>,
    ) -> Result<Value> {
        let mut items = Vec::with_capacity(self.rows.len());
        for (real, version, address, scope) in &self.rows {
            let row = memory.pinned(&self.resource, real, *version)?;
            let mut item = row.view(address, scope);
            if let Some(pid) = link_pid
                && real != "system"
            {
                item["_links"]["read"] = crate::hypermedia::memory_page::read_link(
                    pid,
                    address,
                    *version,
                    address,
                    row.content.split('\n').count(),
                    &row.content,
                );
            }
            items.push(item);
        }
        let system = match self.system_version {
            Some(version) => memory.pinned(&self.resource, "system", version)?.content,
            None => String::new(),
        };
        Ok(json!({"system":system,"items":items}))
    }
}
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
                .push_back(crate::runtime::invocation::routing::Pending {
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
        let selector = if selector.is_empty() {
            body["selector"].as_str().unwrap_or("")
        } else {
            selector
        };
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
            let rows = page["items"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|r| {
                    (
                        r["real"].as_str().unwrap_or_default().to_owned(),
                        r["version"].as_u64().unwrap_or(1),
                        r["address"].as_str().unwrap_or_default().to_owned(),
                        r["name"].as_str().unwrap_or_default().to_owned(),
                    )
                })
                .collect();
            let turns = page["items"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|row| row["turn_id"].as_str().map(str::to_owned))
                .collect();
            Some(Snapshot {
                turns,
                handle: grant.handle.clone(),
                selector: selector.into(),
                resource: grant.resource_id.clone(),
                rows,
                system_version: if page["system"].as_str().is_some_and(|s| !s.is_empty()) {
                    self.pool
                        .store
                        .memory
                        .row(&grant.resource_id, "system")?
                        .map(|row| row.version)
                } else {
                    None
                },
            })
        } else {
            None
        };
        let value = self.begin_broker(
            &reply.caller,
            &json!({
                "target":target.instance_id, "method":kind, "params":body,
                "options":{
                    "selector":selector,
                    "committed_history":snapshot.is_some(),"context_limit":self.cores.context_limit(),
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
                json!({"text":crate::runtime::jobs::preview(body.get("question").unwrap_or(&body))}),
            );
            if let Some(snapshot) = snapshot {
                if let Some(turn) = self.continuations.get_mut(&reply.id)
                    && let Some(results) = self.pool.store.memory.results.get(&target.instance_id)
                {
                    turn.visible.extend(
                        results
                            .entries
                            .iter()
                            .filter(|e| e.committed && snapshot.turns.contains(&e.turn))
                            .map(|e| (e.reference.clone(), None)),
                    );
                }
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
