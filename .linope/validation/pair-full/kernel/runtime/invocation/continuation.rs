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
use std::collections::BTreeSet;

#[derive(Default)]
pub(crate) struct Turn {
    trace: TraceMeta,
    caller: Option<crate::trace::context::ExecutionContext>,
    messages: Vec<Value>,
    tools: Vec<Value>,
    offered: Vec<Value>,
    allowed: BTreeSet<String>,
    batch: Vec<Call>,
    private_results: Vec<Value>,
}

struct Call {
    request: String,
    id: String,
    send: bool,
    producer: String,
    result: Option<Value>,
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

    // An internal child has no login credentials or admin session. Its connection
    // key is the child request, valid only for the lifetime of this batch.
    pub(crate) fn model_allows(
        &self,
        caller: &crate::communication::identity::Identity,
        cap: &str,
    ) -> bool {
        caller.role == "model_tool"
            && self
                .roots
                .get(&caller.connection_id)
                .and_then(|id| self.continuations.get(id))
                .is_some_and(|turn| {
                    turn.allowed.contains(cap)
                        && turn
                            .batch
                            .iter()
                            .any(|c| c.request == caller.connection_id && c.result.is_none())
                })
            && self.policies.plugin_reason(cap).is_none()
    }

    pub(crate) fn begin_continuation(
        &mut self,
        job: &Inflight,
        value: Result<Value>,
    ) -> Result<()> {
        let id = &job.parent_request_id;
        self.continuations.get_mut(id).unwrap().caller = Some(job.caller.clone());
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
            for tool in &turn.tools {
                if tool["name"] == "process_start" {
                    turn.allowed.extend(
                        rows(&tool["parameters"]["properties"]["capability"]["enum"])
                            .iter()
                            .filter_map(Value::as_str)
                            .filter(|s| s.starts_with("tools."))
                            .map(str::to_string),
                    );
                }
            }
        } else {
            let question = self.questions_by_turn.get(id).cloned().unwrap_or_default();
            turn.messages = vec![
                json!({"role":"user","content":format!("{question}\nProcess result: {}",output.as_str().map(str::to_owned).unwrap_or_else(||output.to_string()))}),
            ];
        }
        self.request_next(id)
    }

    fn request_next(&mut self, id: &str) -> Result<()> {
        let (reply, _, _) = self.commands[id].clone();
        let turn = self.continuations.get_mut(id).unwrap();
        let mut ready = BTreeSet::new();
        turn.allowed.retain(|cap| {
            self.policies.plugin_reason(cap).is_none()
                && self.plugins.get(cap).is_ok_and(|p| p.unavailable.is_none())
        });
        for proc in self.instances.values().filter(|i| {
            i.ready
                && !self.services.contains(&i.instance_id)
                && turn.allowed.contains(&i.capability)
        }) {
            if let Ok(p) = self.plugins.get(&proc.capability) {
                for s in rows(&p.descriptor["schemas"]) {
                    if let Some(name) = s["name"].as_str() {
                        ready.insert(name.to_owned());
                    }
                }
            }
        }
        turn.offered = turn
            .tools
            .iter()
            .filter(|s| match s["name"].as_str() {
                Some("process_start") => !turn.allowed.is_empty(),
                Some("process_list" | "ping") => true,
                Some(name) => ready.contains(name),
                None => false,
            })
            .cloned()
            .collect();
        for tool in &mut turn.offered {
            if tool["name"] == "process_start" {
                tool["parameters"]["properties"]["capability"]["enum"] = json!(turn.allowed);
            }
        }
        let body = json!({"messages":turn.messages,"tools":turn.offered});
        if let Err(e) = self.model_request(&reply.caller, reply.rpc, &body, Some(id.into()), None) {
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
        let turn = &self.continuations[id];
        let offered = turn
            .offered
            .iter()
            .find(|s| s["name"] == name)
            .ok_or_else(|| usage("Operation not offered"))?;
        check_arguments(&offered["parameters"], &args)?;
        let argv = match name {
            "process_list" => json!(["process", "list"]),
            "process_start" => {
                let cap = args["capability"].as_str().unwrap_or_default();
                if !turn.allowed.contains(cap) {
                    return Err(usage("Capability not allowed"));
                }
                self.guard_plugin(cap)?;
                json!(["process", "start", cap])
            }
            "ping" => {
                let pid = args["pid"].to_string();
                let target = self.by_pid(&pid)?;
                if !turn.allowed.contains(&target.capability)
                    || self.services.contains(&target.instance_id)
                {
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
                if !turn.allowed.contains(&target.capability)
                    || self.services.contains(&target.instance_id)
                {
                    return Err(usage("Tool target not allowed"));
                }
                self.guard_plugin(&target.capability)?;
                self.tool_scope(&target)?;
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
        for call in calls {
            let name = call["name"].as_str().unwrap_or_default();
            let args = &call["arguments"];
            let request = rid();
            self.track_child(id, &request);
            let producer = match name {
                "process_list" | "process_start" | "ping" => "kernel".to_string(),
                _ => self
                    .by_pid(&args["pid"].to_string())
                    .map(|i| i.capability)
                    .unwrap_or_else(|_| "kernel".into()),
            };
            self.continuations.get_mut(id).unwrap().batch.push(Call {
                request: request.clone(),
                id: call["id"].as_str().unwrap().to_owned(),
                send: args["with_model"] != false,
                producer,
                result: None,
            });
            let reply = Reply {
                caller: crate::communication::identity::Identity {
                    role: "model_tool".into(),
                    connection_id: request.clone(),
                    instance_id: "kernel".into(),
                    pid: 0,
                    generation: 0,
                    epoch: self.epoch.clone(),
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
        let Some(turn) = self.continuations.get_mut(root) else {
            return;
        };
        let Some(call) = turn.batch.iter_mut().find(|c| c.request == request) else {
            return;
        };
        call.result = Some(value.unwrap_or_else(|e| json!({"error":e.message})));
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
        if let Ok(answer) = &mut result
            && !turn.private_results.is_empty()
        {
            answer["tool_results"] = Value::Array(turn.private_results);
        }
        let saved = match &result {
            Ok(v) => json!({"completed":true,"request_id":id,"result":v}),
            Err(e) => json!({"completed":false,"request_id":id,"error":e.message}),
        };
        if let Some(caller) = turn.caller {
            self.complete_live(
                &caller,
                if self.broker.is_cancelled(id) {
                    "cancelled"
                } else if result.is_ok() {
                    "completed"
                } else {
                    "failed"
                },
                saved.clone(),
            );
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
        self.broker
            .results
            .insert((reply.caller.instance_id.clone(), id.to_owned()), saved);
        self.answer_rpc(reply, Some(pid), result)
    }
}
