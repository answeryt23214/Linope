//! Defer serial targets without blocking the mailbox pump. Only calls by
//! capability may be routed to another instance. PID deliveries stay pinned.
use crate::{
    KernelError, Result,
    communication::identity::Identity,
    load_balancing::{hints::Seat, process_scale::open_peer},
    process::instance::Instance,
    resource::definition::{ResourceGrant, ResourceShareMode},
    resource::memory::token_meter::estimate_tokens,
    runtime::{KernelRuntime, LaunchData, Reply, rid},
    scheduler::route::available_peer,
};
use serde_json::{Value, json};
use std::time::{Duration, Instant};

#[derive(Clone)]
pub(crate) struct ToolBinding {
    pub capability: String,
    pub schema: Value,
    pub scope: Vec<ResourceGrant>,
}

#[derive(Default)]
pub(crate) struct ToolWait {
    target: String,
    starting: bool,
    failed: bool,
}
enum Selection {
    Ready(String),
    Wait(ToolWait),
}

pub(crate) enum Pending {
    Pinned {
        reply: Reply,
        target: Instance,
        kind: String,
        body: Value,
        selector: String,
        sender: Option<i64>,
    },
    Tool {
        reply: Reply,
        params: Value,
        wait: ToolWait,
    },
}
impl Pending {
    pub fn running(&self) -> Option<Value> {
        match self {
            Self::Pinned {
                reply,
                target,
                body,
                ..
            } => Some(
                json!({"pid":target.pid,"instance_id":target.instance_id,"request_id":reply.id,"state":"waiting","pc":"waiting","text":crate::runtime::output_text(body)}),
            ),
            _ => None,
        }
    }
    fn target(&self) -> &str {
        match self {
            Self::Pinned { target, .. } => &target.instance_id,
            Self::Tool { wait, .. } => &wait.target,
        }
    }
}
impl KernelRuntime {
    pub(crate) fn ensure_tool(&mut self, cap: &str) -> Result<String> {
        self.ensure_binding(cap, None)
    }
    fn ensure_binding(&mut self, cap: &str, expected: Option<&[ResourceGrant]>) -> Result<String> {
        if let Some(id) = self.tool_instances.get(cap)
            && self.instances.get(id).is_some_and(|p| p.capability == cap)
        {
            if let Some(scope) = expected
                && self.tool_scope(&self.instances[id])? != scope
            {
                return Err(KernelError::permission("Tool resource changed"));
            }
            return Ok(id.clone());
        }
        if expected.is_some_and(|scope| {
            scope
                .iter()
                .any(|g| g.share_mode == ResourceShareMode::Exclusive)
        }) {
            return Err(KernelError::runtime("Private tool instance exited"));
        }
        // Only kernel-owned peers may replace a lost service. Never adopt a
        // manually launched process, even if it happens to use the same tool.
        let peer = self
            .managed
            .keys()
            .filter_map(|id| self.instances.get(id))
            .filter(|p| {
                p.capability == cap
                    && self
                        .tool_scope(p)
                        .is_ok_and(|scope| expected.is_none_or(|grants| scope == grants))
            })
            .min_by_key(|p| !p.ready)
            .map(|p| p.instance_id.clone());
        let id = if let Some(id) = peer {
            id
        } else {
            let id = self.launch_declared(cap, LaunchData::default(), true)?;
            if let Some(scope) = expected
                && !self
                    .tool_scope(&self.instances[&id])
                    .is_ok_and(|grants| grants == scope)
            {
                self.stop(&self.administrator(), &json!({"instance_id":id}))?;
                return Err(KernelError::permission("Tool resource changed"));
            }
            self.managed.insert(id.clone(), Instant::now());
            id
        };
        self.tool_instances.insert(cap.into(), id.clone());
        Ok(id)
    }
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
    pub(crate) fn has_room(&self, id: &str, body: &Value) -> Result<bool> {
        let (active, occupied, window) = self.load(id, body)?;
        Ok(active < self.capacity(id) && window.is_none_or(|limit| occupied <= limit))
    }
    // Compare approved bindings, never the bearer handles of different instances.
    pub(crate) fn tool_scope(&self, p: &Instance) -> Result<Vec<ResourceGrant>> {
        let grants = self.pool.grants_for(p.pid)?;
        if self
            .config
            .get(&p.instance_id)
            .is_none_or(|c| c.grant_count != grants.len())
        {
            return Err(KernelError::permission("Tool authorization changed"));
        }
        let mut scope = Vec::new();
        for g in grants {
            if g.instance_id != p.instance_id
                || g.generation != p.generation
                || (g.policy_version != 0 && g.policy_version != self.policies.version)
            {
                return Err(KernelError::permission("Stale tool binding"));
            }
            self.pool.authorize(&g.handle, p.pid)?;
            let mut grant = g.clone();
            grant.handle.clear();
            grant.instance_id.clear();
            grant.generation = 0;
            grant.operations.sort();
            scope.push(grant);
        }
        scope.sort_by(|a, b| (&a.kind, &a.alias).cmp(&(&b.kind, &b.alias)));
        Ok(scope)
    }
    pub(crate) fn tool_request(
        &mut self,
        caller: &Identity,
        rpc: Option<Value>,
        params: &Value,
        wait: ToolWait,
    ) -> Result<Value> {
        let origin = params["request_id"].as_str().unwrap_or("");
        let exec = self.execution(caller, origin)?;
        let args = &params["arguments"];
        let name = args["name"].as_str().unwrap_or("");
        let tool = self
            .config
            .get(&caller.instance_id)
            .and_then(|c| c.tools.get(name))
            .cloned()
            .ok_or_else(|| KernelError::permission("Tool is not authorized"))?;
        self.guard_plugin(&tool.capability)?;
        let selection = self.select_tool(&tool, &args["body"], wait)?;
        self.set_task_state(&exec, "wait_tool");
        let wait = match selection {
            Selection::Ready(id) => {
                let call = json!({
                    "target": id, "method": "tool", "params": args["body"],
                    "request_id": rid(), "origin": origin,
                });
                return self.begin_broker(caller, &call, rpc);
            }
            Selection::Wait(wait) => wait,
        };
        let reply = Reply {
            caller: caller.clone(),
            rpc,
            id: origin.into(),
        };
        self.queue_clock(origin);
        self.pending.push_back(Pending::Tool {
            reply,
            params: params.clone(),
            wait,
        });
        self.defer_reply = true;
        Ok(Value::Null)
    }
    fn select_tool(
        &mut self,
        tool: &ToolBinding,
        body: &Value,
        wait: ToolWait,
    ) -> Result<Selection> {
        let cap = &tool.capability;
        let failed = wait.failed || (wait.starting && !self.instances.contains_key(&wait.target));
        if failed
            && !self.tool_instances.contains_key(cap)
            && !self
                .managed
                .keys()
                .any(|id| self.instances.get(id).is_some_and(|p| &p.capability == cap))
        {
            return Err(KernelError::runtime("Tool failed to start"));
        }
        let primary = self.ensure_binding(cap, Some(&tool.scope))?;
        let shared = self.config[&primary].scheduling.replicable
            && !tool.scope.is_empty()
            && tool.scope.iter().all(|g| {
                g.share_mode == ResourceShareMode::Shared
                    && g.operations
                        .iter()
                        .all(|op| matches!(op.as_str(), "read" | "list" | "stat"))
            });
        if !shared && !wait.target.is_empty() && wait.target != primary {
            return Err(KernelError::runtime("Pinned tool exited"));
        }
        let mut seats = Vec::new();
        let mut starting = None;
        for (id, p) in self.instances.iter().filter(|(id, p)| {
            &p.capability == cap && (**id == primary || (shared && self.managed.contains_key(*id)))
        }) {
            if *id != primary
                && (!self.config[id].scheduling.replicable
                    || !self.tool_scope(p).is_ok_and(|s| s == tool.scope))
            {
                continue;
            }
            if !p.ready {
                starting = Some(id.clone());
                continue;
            }
            let (claimed, occupied, window) = self.load(id, body)?;
            let grant = tool.scope.first();
            seats.push(Seat {
                process_id: id.clone(),
                resource_id: grant.map(|g| g.resource_id.clone()).unwrap_or_default(),
                capability_id: cap.clone(),
                kind: "tool".into(),
                identity: grant.map(ResourceGrant::identity).unwrap_or_default(),
                pending: self
                    .pending
                    .iter()
                    .filter(|item| item.target() == id)
                    .count(),
                claimed,
                capacity: self.capacity(id),
                occupied,
                window,
                limits: Default::default(),
                share_mode: if shared { "shared" } else { "exclusive" }.into(),
                handle: String::new(),
                rtt_ms: self.config[id].rtt_ms,
            });
        }
        let count = seats.len();
        if let Some(id) = available_peer(seats)? {
            if let Some(time) = self.managed.get_mut(&id) {
                *time = Instant::now();
            }
            return Ok(Selection::Ready(id));
        }
        let budget = std::thread::available_parallelism().map_or(2, |n| n.get().max(2));
        let replicas = self
            .managed
            .keys()
            .filter(|id| !self.tool_instances.values().any(|v| v == *id))
            .count();
        let mut failed = failed;
        if !failed && starting.is_none() && shared && count < budget && replicas < budget {
            match open_peer(
                &mut || self.launch_declared(cap, LaunchData::default(), true),
                count,
                budget,
            ) {
                Ok(id)
                    if self
                        .tool_scope(&self.instances[&id])
                        .is_ok_and(|scope| scope == tool.scope)
                        && self.config[&id].scheduling.replicable =>
                {
                    self.managed.insert(id.clone(), Instant::now());
                    starting = Some(id);
                }
                Ok(id) => {
                    self.stop(&self.administrator(), &json!({"instance_id":id}))?;
                    return Err(KernelError::permission("Replica resource mismatch"));
                }
                Err(error) if count == 0 => return Err(error),
                Err(_) => failed = true,
            }
        }
        Ok(Selection::Wait(ToolWait {
            starting: starting.is_some(),
            target: starting.unwrap_or(primary),
            failed,
        }))
    }
    pub(crate) fn referenced(&self, id: &str) -> bool {
        self.broker
            .inflight
            .values()
            .any(|j| j.target_instance == id || j.caller.instance_id == id)
            || self.pending.iter().any(|p| p.target() == id)
            || self
                .startups
                .iter()
                .any(|s| s.dependencies.iter().any(|dep| dep == id))
    }
    pub(crate) fn advance_pending(&mut self) -> Result<()> {
        // Process each waiter at most once per pump; keep the other waiters
        // visible to load accounting during retries.
        for _ in 0..self.pending.len() {
            let Some(item) = self.pending.pop_front() else {
                break;
            };
            self.defer_reply = false;
            let (reply, result) = match item {
                Pending::Pinned {
                    reply,
                    target,
                    kind,
                    body,
                    selector,
                    sender,
                } => {
                    let result = if self.broker.is_cancelled(&reply.id) || self.expired(&reply.id) {
                        Err(KernelError::runtime("Cancelled"))
                    } else if !self.instances.get(&target.instance_id).is_some_and(|p| {
                        p.pid == target.pid && p.generation == target.generation && p.ready
                    }) {
                        Err(KernelError::runtime("Target exited"))
                    } else {
                        self.deliver(&reply, target, &kind, body, &selector, sender)
                    };
                    (reply, result)
                }
                Pending::Tool {
                    reply,
                    params,
                    wait,
                } => {
                    let result =
                        self.operate_waiting(&reply.caller, &params, reply.rpc.clone(), wait);
                    (reply, result)
                }
            };
            if !self.defer_reply {
                self.answer_rpc(reply, None, result)?;
            }
        }
        let mut expired = Vec::new();
        for (id, since) in &self.managed {
            let Some(p) = self.instances.get(id) else {
                continue;
            };
            if !p.ready {
                if since.elapsed() > Duration::from_secs(20) {
                    expired.push(id.clone());
                }
            } else if since.elapsed() > Duration::from_secs(5)
                && !self.tool_instances.values().any(|v| v == id)
                && !self.broker.busy.contains(id)
                && !self.referenced(id)
            {
                expired.push(id.clone());
            }
        }
        for id in expired {
            self.stop(&self.administrator(), &json!({"instance_id":id}))?;
        }
        Ok(())
    }
}
