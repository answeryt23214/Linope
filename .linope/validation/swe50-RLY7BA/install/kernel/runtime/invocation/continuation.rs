//! A load with model owns one reply. Drive handles only inference, while each
//! requested operation goes through the regular command grammar and review.
use crate::{
    Result,
    command::grammar::{dispatch, parser::usage},
    communication::broker::Inflight,
    resource::memory::records::TraceMeta,
    runtime::{KernelRuntime, Reply, rid},
};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

#[derive(Default)]
pub(crate) struct Turn {
    trace: TraceMeta,
    caller: Option<crate::trace::context::ExecutionContext>,
    messages: Vec<Value>,
    tools: Vec<Value>,
    offered: Vec<Value>,
    pub(crate) owner: Option<crate::trace::context::ExecutionContext>,
    batch: Vec<Call>,
    pub(crate) visible: BTreeMap<String, Option<Arc<String>>>,
    private_results: Vec<Value>,
}

struct Call {
    request: String,
    id: String,
    send: bool,
    producer: String,
    grant: Option<String>,
    result: Option<Value>,
}

impl Turn {
    pub(crate) fn pin_result(
        &mut self,
        request: &str,
        entry: &crate::resource::memory::runtime::ToolResult,
    ) -> Result<()> {
        let slot = self
            .visible
            .get_mut(&entry.reference)
            .ok_or_else(|| usage("Result not offered in this turn"))?;
        let call = self
            .batch
            .iter_mut()
            .find(|call| call.request == request)
            .ok_or_else(|| usage("Inactive tool call"))?;
        // Keep the original producer for policy checks on subsequent model requests.
        call.producer.clone_from(&entry.source);
        *slot = Some(entry.text.clone());
        Ok(())
    }
}

fn rows(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}

fn check_arguments(schema: &Value, args: &Value) -> Result<()> {
    let fields = args
        .as_object()
        .ok_or_else(|| usage("Expected tool arguments object"))?;
    for key in rows(&schema["required"]).iter().filter_map(Value::as_str) {
        if !fields.contains_key(key) {
            return Err(usage(format!("Missing parameter: {key}")));
        }
    }
    for (name, value) in fields {
        let prop = &schema["properties"][name];
        let valid = match prop["type"].as_str() {
            Some("integer") => value.is_i64(),
            Some("number") => value.is_number(),
            Some("boolean") => value.is_boolean(),
            Some("string") => value.is_string(),
            Some("array") => value.is_array(),
            Some("object") => value.is_object(),
            _ => !prop.is_null(),
        };
        if let Some(n) = value.as_f64()
            && (prop["minimum"].as_f64().is_some_and(|lo| n < lo)
                || prop["maximum"].as_f64().is_some_and(|hi| n > hi))
        {
            return Err(usage(format!("Parameter out of range: {name}")));
        }
        if !valid || (prop["enum"].is_array() && !rows(&prop["enum"]).contains(value)) {
            return Err(usage(format!("Invalid parameter: {name}")));
        }
    }
    Ok(())
}

impl KernelRuntime {
    pub(crate) fn provides_model_input(&self, capability: &str) -> bool {
        self.plugins
            .get(capability)
            .is_ok_and(|p| p.descriptor["model_input"] == true)
    }

    pub(crate) fn turn_identity(
        &self,
        id: &str,
    ) -> Result<crate::communication::identity::Identity> {
        let exec = self
            .continuations
            .get(id)
            .and_then(|t| t.owner.as_ref())
            .ok_or_else(|| usage("Inactive model turn"))?;
        let p = self
            .instances
            .get(&exec.instance_id)
            .filter(|p| p.ready && p.pid == exec.pid && exec.kernel_epoch == self.epoch)
            .ok_or_else(|| usage("Owner exited"))?;
        self.guard_plugin(&p.capability)?;
        self.tool_scope(p)?;
        let owner = self.sessions.identity_of(&self.epoch, &p.connection_id)?;
        if owner.instance_id != p.instance_id
            || owner.generation != p.generation
            || owner.pid != p.pid
            || self.broker.is_cancelled(id)
            || self.expired(id)
        {
            return Err(usage("Inactive turn owner"));
        }
        Ok(owner)
    }

    pub(crate) fn begin_continuation(
        &mut self,
        job: &Inflight,
        value: Result<Value>,
    ) -> Result<()> {
        let id = &job.parent_request_id;
        let turn = self.continuations.get_mut(id).unwrap();
        turn.caller = Some(job.caller.clone());
        turn.owner = Some(job.target.clone());
        let context = self
            .instances
            .get(&job.target_instance)
            .is_some_and(|i| self.provides_model_input(&i.capability));
        let output = match value {
            Ok(v) => v,
            Err(e) => return self.end_turn(id, Err(e)),
        };
        let turn = self.continuations.get_mut(id).unwrap();
        turn.trace = job.target.trace_meta();
        turn.trace.request_id = id.clone();
        // An arbitrary plugin result cannot inject system instructions or tools.
        if context {
            turn.messages = rows(&output["messages"]).to_vec();
            if turn.messages.is_empty() {
                return self.end_turn(id, Err(usage("Empty model context")));
            }
            turn.tools = rows(&output["tools"]).to_vec();
        } else {
            let question = self.questions_by_turn.get(id).cloned().unwrap_or_default();
            turn.messages = vec![
                json!({"role":"user","content":format!("{question}\nProcess result: {}",output.as_str().map(str::to_owned).unwrap_or_else(||output.to_string()))}),
            ];
        }
        self.request_next(id)
    }

    pub(crate) fn valid_source(
        &self,
        who: &crate::communication::identity::Identity,
        entry: &crate::resource::memory::runtime::ToolResult,
    ) -> bool {
        self.guard_plugin(&entry.source).is_ok()
            && self
                .verify_grant(who, &entry.grant, "call")
                .is_ok_and(|g| g.kind == "tool" && g.policy_version == entry.policy)
            && self
                .verify_grant(who, &entry.memory, "read")
                .is_ok_and(|g| g.kind == "memory")
    }
    fn retain_output(&mut self, id: &str, grant: &str, source: &str, value: Value) -> Value {
        let Ok(who) = self.turn_identity(id) else {
            return json!({"error":"Owner exited"});
        };
        let Ok(tool) = self.verify_grant(&who, grant, "call") else {
            return json!({"error":"Tool permission revoked"});
        };
        let Some(memory) = self
            .pool
            .grants_for(who.pid)
            .ok()
            .and_then(crate::scheduler::access::memory_grant)
            .filter(|g| g.allows("read"))
        else {
            return value;
        };
        let memory = memory.handle.clone();
        let reference = crate::resource::lease::random_hex(12);
        // Cache a separate snapshot for later reads. The current reply stays intact.
        let mut text = match &value {
            Value::String(s) => s.clone(),
            v => v.to_string(),
        };
        let mut label = source.to_string();
        // The read plugin returns a JSON envelope. Its numbered content defines the lines.
        if source == "tools.read"
            && let Ok(mut record) = serde_json::from_str::<Value>(&text)
        {
            if record["success"] == false {
                return value;
            }
            if let Some(path) = record["path"].as_str() {
                label = path.chars().take(240).collect();
            }
            if let Some(Value::String(content)) = record.get_mut("content").map(Value::take) {
                text = content;
            }
        }
        let lines = text.split('\n').count();
        let entry = crate::resource::memory::runtime::ToolResult {
            reference: reference.clone(),
            turn: id.into(),
            committed: false,
            source: source.into(),
            policy: tool.policy_version,
            grant: grant.into(),
            memory,
            text: text.into(),
            lines,
            label,
        };
        if !self
            .pool
            .store
            .memory
            .results
            .entry(who.instance_id)
            .or_default()
            .store(entry, 16 * 1024 * 1024)
        {
            return value;
        }
        self.continuations
            .get_mut(id)
            .unwrap()
            .visible
            .insert(reference, None);
        value
    }
    fn request_next(&mut self, id: &str) -> Result<()> {
        let who = match self.turn_identity(id) {
            Ok(who) => who,
            Err(e) => return self.end_turn(id, Err(e)),
        };
        let ready: BTreeSet<_> = self
            .visible_tool_schemas(&who)
            .into_iter()
            .filter_map(|s| s["name"].as_str().map(str::to_owned))
            .collect();
        let allowed: BTreeSet<_> = self.continuations[id]
            .tools
            .iter()
            .filter(|t| t["name"] == "process_start")
            .flat_map(|s| rows(&s["parameters"]["properties"]["capability"]["enum"]))
            .filter_map(Value::as_str)
            .filter(|cap| {
                cap.starts_with("tools.")
                    && self.require_target(&who, "start", cap).is_ok()
                    && self.guard_plugin(cap).is_ok()
                    && self.plugins.get(cap).is_ok_and(|p| p.unavailable.is_none())
            })
            .map(str::to_owned)
            .collect();
        let current = &self.continuations[id];
        // A full preview can contain 40,000 four-byte characters plus link fields.
        let mut link_budget = (self.cores.context_limit() / 4).clamp(160 * 1024, 256 * 1024);
        let earlier: Vec<_> = self
            .pool
            .store
            .memory
            .results
            .get(&who.instance_id)
            .into_iter()
            .flat_map(|r| r.entries.iter().rev())
            .filter(|e| {
                e.committed
                    && current.visible.contains_key(&e.reference)
                    && self.valid_source(&who, e)
            })
            .map(|e| {
                crate::hypermedia::memory_page::read_link(
                    who.pid,
                    &format!("result/{}", e.reference),
                    1,
                    &e.label,
                    e.lines,
                    &e.text,
                )
            })
            .take_while(|v| {
                let size = crate::file_system::message::payload_bytes(v);
                if size > link_budget {
                    return false;
                }
                link_budget -= size;
                true
            })
            .collect();
        let history = self.snapshots.get(id).is_some_and(|p| !p.rows.is_empty());
        let turn = self.continuations.get_mut(id).unwrap();
        turn.offered = turn
            .tools
            .iter()
            .filter(|s| match s["name"].as_str() {
                Some("process_show") => history || !turn.visible.is_empty(),
                Some("process_start") => !allowed.is_empty(),
                Some("process_list" | "ping") => true,
                Some(name) => ready.contains(name),
                None => false,
            })
            .cloned()
            .collect();
        for tool in &mut turn.offered {
            if tool["name"] == "process_start" {
                tool["parameters"]["properties"]["capability"]["enum"] = json!(allowed);
            }
        }
        let mut body = json!({"messages":turn.messages,"tools":turn.offered});
        if !earlier.is_empty() {
            let messages = body["messages"].as_array_mut().unwrap();
            let pos = messages
                .iter()
                .rposition(|m| m["role"] == "user")
                .unwrap_or(0);
            messages.insert(pos,json!({"role":"user","content":json!({"previous_tool_results":earlier}).to_string()}));
        }
        if let Err(e) = self.model_request(&who, None, &body, Some(id.into()), None) {
            return self.end_turn(id, Err(e));
        }
        Ok(())
    }

    pub(super) fn tool_command(
        &self,
        id: &str,
        name: &str,
        mut args: Value,
    ) -> Result<dispatch::Command> {
        let who = self.turn_identity(id)?;
        let turn = &self.continuations[id];
        let offered = turn
            .offered
            .iter()
            .find(|s| s["name"] == name)
            .ok_or_else(|| usage("Operation not offered"))?;
        check_arguments(&offered["parameters"], &args)?;
        let argv = match name {
            "process_list" => json!(["process", "list"]),
            "process_show" => {
                let mut argv = vec![
                    "process".into(),
                    "show".into(),
                    args["pid"].to_string(),
                    args["selector"].as_str().unwrap_or_default().to_owned(),
                ];
                for key in ["version", "start", "end", "offset"] {
                    if let Some(value) = args.get(key) {
                        argv.extend([format!("--{key}"), value.to_string()]);
                    }
                }
                json!(argv)
            }
            "process_start" => {
                let cap = args["capability"].as_str().unwrap_or_default();
                self.require_target(&who, "start", cap)?;
                self.guard_plugin(cap)?;
                json!(["process", "start", cap])
            }
            "ping" => {
                let pid = args["pid"].to_string();
                let target = self.by_pid(&pid)?;
                if !self.visible_instance(&who, &target) {
                    return Err(usage("Target not allowed"));
                }
                self.guard_plugin(&target.capability)?;
                json!(["ping", pid])
            }
            _ => {
                let fields = args.as_object_mut().unwrap();
                let pid = fields.remove("pid").unwrap_or_default().to_string();
                let send = fields
                    .remove("with_model")
                    .and_then(|v| v.as_bool())
                    .ok_or_else(|| usage("Missing with_model"))?;
                let target = self.by_pid(&pid)?;
                self.authorize_tool(&who, &target, &args)?;
                let schemas = rows(&self.plugins.get(&target.capability)?.descriptor["schemas"]);
                let schema = schemas
                    .iter()
                    .find(|s| s["name"] == name)
                    .ok_or_else(|| usage("PID does not provide this operation"))?;
                check_arguments(&schema["parameters"], &args)?;
                let body = if schemas.len() > 1 {
                    json!({"name":name,"arguments":args})
                } else {
                    args
                };
                if send {
                    json!(["load", "tool", pid, "with", "model", "--", body.to_string()])
                } else {
                    json!(["load", "tool", pid, "--", body.to_string()])
                }
            }
        };
        dispatch::parse(&json!({"argv":argv}))
    }

    pub(crate) fn accept_model_turn(&mut self, id: &str, value: Result<Value>) -> Result<()> {
        let who = match self.turn_identity(id) {
            Ok(who) => who,
            Err(e) => return self.end_turn(id, Err(e)),
        };
        let value = match value {
            Ok(v) => v,
            Err(e) => return self.end_turn(id, Err(e)),
        };
        if value["type"] != "model_turn" || !value["blocks"].is_array() {
            return self.end_turn(id, Err(usage("Invalid model turn")));
        }
        let blocks = rows(&value["blocks"]);
        let calls: Vec<_> = blocks.iter().filter(|b| b["type"] == "tool-call").collect();
        if calls.is_empty() {
            if value["finish_reason"] == "tool_calls" {
                return self.end_turn(id, Err(usage("Unfinished model/tool turn")));
            }
            return self.end_turn(id, Ok(value));
        }
        let mut ids = BTreeSet::new();
        let mut functions = vec![];
        for call in &calls {
            let Some(call_id) = call["id"]
                .as_str()
                .filter(|s| !s.is_empty() && ids.insert(*s))
            else {
                return self.end_turn(id, Err(usage("Missing or duplicate tool_call_id")));
            };
            functions.push(json!({"type":"function","id":call_id,"function":{"name":call["name"],"arguments":call["arguments"].to_string()}}));
        }
        let text = |kind: &str| {
            blocks
                .iter()
                .filter(|b| b["type"] == kind)
                .filter_map(|b| b["text"].as_str())
                .collect::<String>()
        };
        let mut message = json!({"role":"assistant","content":text("text"),"tool_calls":functions});
        let reasoning = text("reasoning");
        if !reasoning.is_empty() {
            message["reasoning_content"] = json!(reasoning);
        }
        self.continuations
            .get_mut(id)
            .unwrap()
            .messages
            .push(message);
        self.set_task_state(&self.continuations[id].owner.clone().unwrap(), "wait_tool");
        for call in calls {
            let name = call["name"].as_str().unwrap_or_default();
            let args = &call["arguments"];
            let request = rid();
            self.track_child(id, &request);
            let producer = match name {
                "process_list" | "process_start" | "process_show" | "ping" => "kernel".to_string(),
                _ => self
                    .by_pid(&args["pid"].to_string())
                    .ok()
                    .filter(|i| self.visible_instance(&who, i))
                    .map(|i| i.capability)
                    .unwrap_or_else(|| "kernel".into()),
            };
            let grant = if producer != "kernel" && args["with_model"] == true {
                self.by_pid(&args["pid"].to_string())
                    .ok()
                    .and_then(|p| self.tool_grant(&who, &p, false).ok())
                    .map(|g| g.handle)
            } else {
                None
            };
            self.continuations.get_mut(id).unwrap().batch.push(Call {
                grant,
                request: request.clone(),
                id: call["id"].as_str().unwrap().to_owned(),
                send: args["with_model"] != false,
                producer,
                result: None,
            });
            let reply = Reply {
                caller: crate::communication::identity::Identity {
                    role: "model_tool".into(),
                    ..who.clone()
                },
                id: request,
                rpc: None,
            };
            self.defer_reply = false;
            let result = self
                .tool_command(id, name, args.clone())
                .and_then(|command| self.review_or_invoke(reply.clone(), command));
            if !self.defer_reply || result.is_err() {
                self.answer_rpc(reply, None, result)?;
            }
        }
        self.defer_reply = false;
        Ok(())
    }

    pub(crate) fn record_tool_result(&mut self, root: &str, request: &str, value: Result<Value>) {
        let Some(turn) = self.continuations.get(root) else {
            return;
        };
        let Some(pos) = turn
            .batch
            .iter()
            .position(|c| c.request == request && c.result.is_none())
        else {
            return;
        };
        let call = &turn.batch[pos];
        let value = match (value, call.grant.clone()) {
            (Ok(value), Some(grant)) => {
                self.retain_output(root, &grant, &call.producer.clone(), value)
            }
            (Ok(value), None) => value,
            (Err(e), _) => json!({"error":e.message}),
        };
        self.continuations.get_mut(root).unwrap().batch[pos].result = Some(value);
    }

    pub(crate) fn resume_ready_turns(&mut self) -> Result<()> {
        let ready: Vec<_> = self
            .continuations
            .iter()
            .filter(|(_, t)| !t.batch.is_empty() && t.batch.iter().all(|c| c.result.is_some()))
            .map(|(id, _)| id.clone())
            .collect();
        for id in ready {
            let turn = self.continuations.get_mut(&id).unwrap();
            let batch = std::mem::take(&mut turn.batch);
            if !batch.iter().any(|c| c.send) {
                turn.private_results.extend(
                    batch
                        .into_iter()
                        .map(|c| json!({"tool_call_id":c.id,"result":c.result})),
                );
                self.end_turn(&id, Ok(json!({})))?;
                continue;
            }
            for call in batch {
                let content = if call.send {
                    let value = call.result.unwrap();
                    value
                        .as_str()
                        .map(str::to_owned)
                        .unwrap_or_else(|| value.to_string())
                } else {
                    turn.private_results
                        .push(json!({"tool_call_id":call.id,"result":call.result}));
                    "结果未回传".into()
                };
                turn.messages
                    .push(json!({"role":"tool","tool_call_id":call.id,"content":content,"producer":{"capability":if call.send {call.producer.as_str()} else {"kernel"}}}));
            }
            self.request_next(&id)?;
        }
        Ok(())
    }

    pub(crate) fn end_turn(&mut self, id: &str, mut result: Result<Value>) -> Result<()> {
        let Some((reply, pid, _)) = self.commands.remove(id) else {
            return Ok(());
        };
        if result.is_ok()
            && let Err(error) = self.turn_identity(id)
        {
            result = Err(error);
        }
        let turn = self.continuations.remove(id).unwrap();
        self.snapshots.remove(id);
        let question = self.questions_by_turn.remove(id).unwrap_or_default();
        if let Ok(answer) = &result
            && answer["type"] == "model_turn"
        {
            let text = rows(&answer["blocks"])
                .iter()
                .filter(|b| b["type"] == "text")
                .filter_map(|b| b["text"].as_str())
                .collect::<String>();
            if let Err(e) = self
                .pool
                .grants_for(pid)
                .map(|g| g.to_vec())
                .and_then(|grants| {
                    crate::scheduler::access::remember_turn_pair(
                        &mut self.pool,
                        &grants,
                        &question,
                        &text,
                        turn.trace,
                    )
                })
            {
                result = Err(e);
            }
        }
        if let Some(owner) = turn.owner.as_ref() {
            let commit = result.as_ref().is_ok_and(|v| v["type"] == "model_turn")
                && self
                    .pool
                    .grants_for(pid)
                    .ok()
                    .and_then(crate::scheduler::access::memory_grant)
                    .is_some_and(|g| g.allows("append"));
            if let Some(store) = self.pool.store.memory.results.get_mut(&owner.instance_id) {
                store.finish(id, commit);
            }
        }
        let saved = match &result {
            Ok(v) => json!({"completed":true,"request_id":id,"result":v}),
            Err(e) => json!({"completed":false,"request_id":id,"error":e.message}),
        };
        let status = if self.broker.is_cancelled(id) {
            "cancelled"
        } else if result.is_ok() {
            "completed"
        } else {
            "failed"
        };
        if let Some(owner) = turn.owner {
            self.complete_live(&owner, status, saved.clone());
            if let Some(table) = self.tasks.get_mut(&owner.pid) {
                table.retire(&owner.task_id);
            }
        }
        if let Some(caller) = turn.caller {
            self.complete_live(&caller, status, saved);
        }
        if let Some(cfg) = self
            .instances
            .values()
            .find(|i| i.pid == pid)
            .and_then(|i| self.config.get_mut(&i.instance_id))
            && cfg.once
            && !self.commands.values().any(|(_, p, _)| *p == pid)
        {
            cfg.expires = Some(std::time::Instant::now());
        }
        if let Ok(answer) = &mut result
            && !turn.private_results.is_empty()
        {
            answer["tool_results"] = Value::Array(turn.private_results);
        }
        self.broker.results.insert(
            (reply.caller.instance_id.clone(), id.to_owned()),
            json!({"completed":result.is_ok(),"request_id":id}),
        );
        self.answer_rpc(reply, Some(pid), result)
    }
}
