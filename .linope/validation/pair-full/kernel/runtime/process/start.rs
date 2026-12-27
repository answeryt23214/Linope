use crate::Result;
use crate::runtime::invocation::routing::ToolBinding;
use crate::{
    command::{
        grammar::parser::{self, usage},
        model::select,
        process::start::parse_start,
    },
    communication::identity::Identity,
    runtime::{KernelRuntime, LaunchData, Reply, Startup},
};
use serde_json::{Value, json};
use std::{collections::BTreeMap, time::Instant};
fn array(value: &Value) -> Vec<String> {
    value
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(str::to_owned)
        .collect()
}

impl KernelRuntime {
    pub(crate) fn spec(&self, name: &str) -> Result<Value> {
        Ok(self.plugins.get(name)?.spec_for(name))
    }
    pub(crate) fn launch_declared(
        &mut self,
        name: &str,
        mut config: LaunchData,
        service: bool,
    ) -> Result<String> {
        let package = self.plugins.get(name)?.clone();
        if (self.policies.is_provider(name) || self.policies.is_provider(package.id()))
            && (!service
                || name != package.id()
                || !self
                    .policies
                    .provider
                    .as_ref()
                    .is_some_and(|p| p.id == name && p.sha256.eq_ignore_ascii_case(&package.hash)))
        {
            return Err(usage("Unapproved policy package or provider alias"));
        }
        if let Some(reason) = &package.unavailable {
            return Err(usage(reason.clone()));
        }
        let spec = package.spec_for(name);
        if let Some(scheduling) = spec.get("scheduling") {
            config.scheduling = serde_json::from_value(scheduling.clone())?;
            if !config.scheduling.thread_safe
                && config.scheduling.capacity.is_some_and(|n| n.get() > 1)
            {
                return Err(usage("Parallel capacity requires a thread-safe capability"));
            }
        }
        let mut resources = spec["resources"].clone();
        config.grant_count = resources.as_array().map_or(0, Vec::len);
        for item in resources.as_array_mut().into_iter().flatten() {
            if item["identity"]["root"] == "${workspace}" {
                item["identity"]["root"] = json!(self.workspace);
            }
        }
        let cache = package.extract(&self.install)?;
        let command = package.command(&cache)?;
        let launched = self.launch_host(&cache, name, &command, resources)?;
        let id = launched["instance_id"].as_str().unwrap().to_owned();
        self.config.insert(id.clone(), config);
        if service {
            self.services.insert(id.clone());
        }
        Ok(id)
    }
    pub(crate) fn initialize(&self, caller: &Identity) -> Result<Value> {
        let cfg = self
            .config
            .get(&caller.instance_id)
            .ok_or_else(|| usage("Unknown process"))?;
        let mut init = json!({"workspace":self.workspace,"changes":cfg.changes});
        // A null limit is reserved for explicitly thread-safe, elastic instances.
        let limit = cfg.scheduling.capacity();
        init["capacity"] = json!((limit != usize::MAX).then_some(limit));
        let package = self
            .plugins
            .get(&self.instances[&caller.instance_id].capability)?;
        init["prompt"] = json!(
            cfg.changes
                .iter()
                .find(|(key, _)| key == "system_prompt")
                .map(|(_, value)| value.clone())
                .unwrap_or(package.system_prompt()?)
        );
        if let Some(card) = package
            .descriptor
            .get("model")
            .and_then(|model| model.get("card"))
        {
            init["card"] = card.clone();
        }
        if !package.private.is_null() && package.private != json!({}) {
            init["private"] = package.private.clone();
        }
        if let Some(schemas) = package.descriptor.get("schemas") {
            init["schemas"] = schemas.clone();
        }
        if self.instances[&caller.instance_id].bootstrap {
            let ceiling = &self.policies.ceiling;
            init["policy"] = json!({"request":self.policies.request_limit().resources,"ceiling":ceiling,"workspace":self.workspace,"mode":self.policies.mode,"base_version":self.policies.version});
        }
        if self.caller_can(caller, "tool", "discover")? {
            init["tools"] = json!(
                cfg.tools
                    .values()
                    .map(|binding| &binding.schema)
                    .collect::<Vec<_>>()
            );
        }
        Ok(init)
    }
    pub(crate) fn ready(&mut self, caller: &Identity, params: &Value) -> Result<Value> {
        let id = &caller.instance_id;
        let instance = self
            .instances
            .get(id)
            .ok_or_else(|| usage("Unknown process"))?;
        if instance.ready || !self.config.contains_key(id) {
            return Err(usage("Invalid readiness transition"));
        }
        if instance.bootstrap {
            self.activate_provider(caller, &params["policy"])?;
        } else if instance.capability.starts_with("model.") {
            let card: &Value = &params["card"];
            if card["capability"] != instance.capability {
                return Err(usage("Invalid model provider"));
            }
            self.config.get_mut(id).unwrap().card = Some(card.clone());
        }
        let instance = self.instances.get_mut(id).unwrap();
        instance.ready = true;
        let capability = instance.capability.clone();
        self.note_diagnostic(
            "info",
            "kernel",
            "process.ready",
            json!({"instance_id": id, "pid": caller.pid, "capability": capability}),
        );
        self.sessions.publish_context(
            "process.started",
            id,
            Some(caller.pid),
            "",
            &self.config[id].request_id,
            json!({"capability": capability, "service": self.services.contains(id)}),
        );
        Ok(json!({"ready":true}))
    }
    fn tool_set(&mut self, name: &str) -> Result<BTreeMap<String, ToolBinding>> {
        let spec = self.spec(name)?;
        let mut tools = BTreeMap::new();
        let ids = array(&spec["tools"]);
        if ids.is_empty() {
            return Ok(tools);
        }
        for tool in ids {
            let primary = self.ensure_tool(&tool)?;
            let scope = self.tool_scope(&self.instances[&primary])?;
            let schemas = self.plugins.get(&tool)?.descriptor["schemas"].clone();
            for schema in schemas.as_array().into_iter().flatten() {
                if let Some(name) = schema["name"].as_str() {
                    if tools.contains_key(name) {
                        return Err(usage(format!(
                            "Tool name {name} is already bound to another capability"
                        )));
                    }
                    tools.insert(
                        name.into(),
                        ToolBinding {
                            capability: tool.clone(),
                            schema: schema.clone(),
                            scope: scope.clone(),
                        },
                    );
                }
            }
        }
        Ok(tools)
    }
    pub(crate) fn schedule_start(
        &mut self,
        reply: &Reply,
        args: &[String],
        model: bool,
    ) -> Result<Value> {
        let inv = if model {
            select::parse_use(args)?
        } else {
            parse_start(args)?
        };
        let name = &inv.position[0];
        if model != name.starts_with("model.") || self.policies.is_provider(name) {
            return Err(usage("Invalid capability for this command"));
        }
        let count = inv
            .options
            .get("count")
            .and_then(Value::as_i64)
            .unwrap_or(1);
        if count < 1 {
            return Err(usage("Count must be at least 1"));
        }
        if model && (!self.models.is_empty() || self.startups.iter().any(|s| s.model)) {
            return Err(usage("model_busy"));
        }
        let changes = parser::changes(inv.options.get("change"))?;
        if changes.iter().any(|(key, _)| key == "api_key") {
            return Err(usage("Use load env to configure credentials"));
        }
        let expires = inv
            .options
            .get("max-runtime-seconds")
            .and_then(Value::as_f64)
            .map(|s| {
                std::time::Duration::try_from_secs_f64(s)
                    .ok()
                    .and_then(|d| Instant::now().checked_add(d))
                    .ok_or_else(|| usage("Invalid duration"))
            })
            .transpose()?;
        let before = self
            .instances
            .keys()
            .cloned()
            .collect::<std::collections::BTreeSet<_>>();
        let result = (|| -> Result<_> {
            if reply.caller.role != "admin" {
                if model || args.len() != 1 || count != 1 {
                    return Err(usage("Only an approved process may be started"));
                }
                self.require_target(&reply.caller, "start", name)?;
            }
            let tools = self.tool_set(name)?;
            let dependencies = tools
                .values()
                .map(|tool| self.tool_instances[&tool.capability].clone())
                .collect();
            let mut ids = vec![];
            for _ in 0..count {
                let config = LaunchData {
                    request_id: reply.id.clone(),
                    changes: changes.clone(),
                    tools: tools.clone(),
                    once: inv.options.get("once") == Some(&Value::Bool(true)),
                    expires,
                    ..Default::default()
                };
                ids.push(self.launch_declared(name, config, model)?);
            }
            Ok((ids, dependencies))
        })();
        let (ids, dependencies) = result.inspect_err(|_| {
            let created: Vec<_> = self
                .instances
                .keys()
                .filter(|id| !before.contains(*id))
                .cloned()
                .collect();
            for id in created {
                let _ = self.stop(&self.administrator(), &json!({"instance_id":id}));
            }
        })?;
        self.startups.push(Startup {
            reply: reply.clone(),
            dependencies,
            ids,
            model,
            since: Instant::now(),
        });
        self.defer_reply = true;
        Ok(Value::Null)
    }
}

use crate::{
    command::grammar::dispatch::Command, file_system::message::FileMessage,
    process::declaration::from_params, resource::policy::requested_ranges, runtime::jobs::Resume,
};
impl KernelRuntime {
    fn ensure_policy_service(&mut self) -> Result<()> {
        if self.policies.sandbox_available {
            return Ok(());
        }
        if self.policies.version != 0 {
            return Err(usage("Policy unavailable"));
        }
        if !self.instances.values().any(|i| i.bootstrap) {
            let id = self
                .policies
                .provider
                .as_ref()
                .ok_or_else(|| usage("No provider"))?
                .id
                .clone();
            self.launch_declared(&id, LaunchData::default(), true)?;
        }
        Ok(())
    }
    pub(crate) fn review_launch(&mut self, caller: &Identity, msg: &FileMessage) -> Result<Value> {
        if self.policies.provider.is_none()
            || msg.params.get("pid").is_some()
            || msg.params["authority"] == "admin"
        {
            return self.launch_process(&msg.params);
        }
        let cap = msg.params["capability"].as_str().unwrap_or("");
        let decl = from_params(&msg.params, cap)?;
        self.ensure_policy_service()?;
        let reply = Reply {
            caller: caller.clone(),
            id: crate::runtime::rid(),
            rpc: msg.id.clone(),
        };
        self.queue_review(
            Some(reply),
            Resume::Launch(msg.params.clone()),
            vec![(cap.into(), requested_ranges(&decl))],
        );
        Ok(Value::Null)
    }
    pub(crate) fn review_or_invoke(&mut self, reply: Reply, command: Command) -> Result<Value> {
        if let Command::Start { args, model } = &command
            && self.policies.provider.is_some()
        {
            let inv = if *model {
                crate::command::model::select::parse_use(args)?
            } else {
                crate::command::process::start::parse_start(args)?
            };
            let name = &inv.position[0];
            let spec = self.spec(name)?;
            let mut pending = Vec::new();
            for cap in std::iter::once(name.as_str()).chain(
                spec["tools"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(Value::as_str),
            ) {
                let decl = from_params(&self.spec(cap)?, cap)?;
                pending.push((cap.to_owned(), requested_ranges(&decl)))
            }
            self.ensure_policy_service()?;
            self.queue_review(Some(reply), Resume::Start(command), pending);
            return Ok(Value::Null);
        }
        self.invoke(&reply, &command)
    }
}
