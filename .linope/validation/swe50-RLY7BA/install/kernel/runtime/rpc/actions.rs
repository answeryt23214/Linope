//! JSON-RPC method dispatch. Each arm hands the request to the module that owns it.
use crate::runtime::KernelRuntime;
use crate::{
    KernelError, Result, communication::identity::Identity, file_system::message::FileMessage,
};
use serde_json::{Value, json};

impl KernelRuntime {
    pub fn dispatch(&mut self, caller: &Identity, message: &FileMessage) -> Result<Value> {
        if caller.epoch != self.epoch {
            return Err(KernelError::permission(
                "The process instance or kernel epoch is no longer valid",
            ));
        }
        let method = message.method.as_deref().unwrap_or("");
        let params = &message.params;
        if caller.role == "plugin" && is_admin_method(method) {
            return Err(KernelError::permission(
                "A plugin window cannot call a management method",
            ));
        }
        match method {
            "secrets.set" if caller.role == "admin" => self.set_secret(params),
            "session.close" if caller.role == "admin" && message.id.is_none() => {
                self.sessions.close_session(&caller.connection_id);
                self.transport.peers.remove(&caller.connection_id);
                self.refresh_resource_access();
                Ok(Value::Null)
            }
            "command.execute" if caller.role == "admin" || caller.role == "capability" => {
                self.execute_command(caller, message)
            }
            "process.init" if caller.role == "capability" => self.initialize(caller),
            "process.ready" if caller.role == "capability" => self.ready(caller, params),
            "process.progress" if caller.role == "capability" => self.progress(caller, params),
            "kernel.ping" => Ok(json!({"pong": true, "epoch": self.epoch})),
            "kernel.snapshot" => self.snapshot(caller),
            "kernel.events" => self.events(caller, params["seq"].as_u64().unwrap_or(0)),
            "kernel.ask" => Ok(self.ask(caller, params)),
            "kernel.pollAnswer" => Ok(self.poll_answer(caller, params)),
            "kernel.answer" => self.answer(caller, params),
            "kernel.cancel" => {
                let request_id = params["request_id"].as_str().unwrap_or("");
                self.cancel_tree(caller, request_id)?;
                Ok(json!({"cancelled": request_id, "stopped": false}))
            }
            "kernel.stop" if caller.role == "admin" => self.request_stop(),
            "policy.install" if caller.role == "admin" => {
                self.change_policy(caller, message, false)
            }
            "policy.changed" if caller.role == "capability" => {
                self.change_policy(caller, message, true)
            }
            "policy.show" if caller.role == "admin" => Ok(self.show_policy()),
            "process.resolve" if caller.role == "capability" => {
                let target = self.by_pid(&params["pid"].to_string())?;
                self.authorize_tool(caller, &target, &params["body"])?;
                let package = self.plugins.get(&target.capability)?;
                let schemas = package.descriptor["schemas"]
                    .as_array()
                    .ok_or_else(|| KernelError::value("Missing operation schema"))?;
                if !schemas.iter().any(|s| s["name"] == params["name"]) {
                    return Err(KernelError::value("PID does not provide this operation"));
                }
                Ok(
                    json!({"pid":target.pid,"instance_id":target.instance_id,"capability":target.capability,"multiple":schemas.len()>1}),
                )
            }
            "process.show" if caller.role == "admin" => self.show_process(
                caller,
                "",
                &crate::command::process::show::Show {
                    pid: crate::runtime::output_text(&params["pid"]),
                    selector: params["selector"].as_str().unwrap_or("").into(),
                    ..Default::default()
                },
            ),
            "process.list" => self.list(caller),
            "process.launch" if caller.role == "admin" => self.review_launch(caller, message),
            "process.stop" => self.stop_external(caller, params),
            "capability.list" => self.capability_list(caller, params),
            "resource.request" if caller.role == "capability" => {
                self.request_target(caller, message)
            }
            "resource.list" => self.resource_list(caller),
            "resource.operate" => self.operate(caller, params, message.id.clone()),
            "context.search" => self.context_search(caller, params),
            "context.read" if params.get("view").and_then(Value::as_str) == Some("diagnostic") => {
                if caller.role != "admin" {
                    Err(KernelError::permission(
                        "The diagnostic view is not authorized",
                    ))
                } else {
                    self.context_read(caller, params)
                }
            }
            "context.read" => self.context_read(caller, params),
            "terminal.open" => self.terminal(caller, "open", params),
            "terminal.read" | "terminal.send" | "terminal.close" => {
                self.terminal(caller, method.trim_start_matches("terminal."), params)
            }
            _ => Err(KernelError::permission(format!(
                "Operation is not authorized: {method}"
            ))),
        }
    }
}

fn is_admin_method(method: &str) -> bool {
    matches!(
        method,
        "secrets.set"
            | "command.execute"
            | "policy.install"
            | "policy.show"
            | "process.launch"
            | "kernel.stop"
    )
}
