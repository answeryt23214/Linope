//! Terminal session ownership stays with the calling instance.
use crate::runtime::KernelRuntime;
use crate::{KernelError, Result, communication::identity::Identity, resource::lease::random_hex};
use serde_json::{Value, json};

impl KernelRuntime {
    pub(crate) fn terminal(
        &mut self,
        caller: &Identity,
        operation: &str,
        params: &Value,
    ) -> Result<Value> {
        if caller.role != "admin" && !self.caller_can(caller, "terminal", operation)? {
            return Err(KernelError::permission(
                "Terminal operation is not authorized",
            ));
        }
        match operation {
            "open" => {
                let id = random_hex(8);
                self.terminals
                    .insert(id.clone(), caller.instance_id.clone());
                Ok(json!({"sessionId": id}))
            }
            "read" | "send" | "close" => {
                let id = params["sessionId"].as_str().unwrap_or("");
                let owner = self.terminals.get(id).ok_or_else(|| {
                    KernelError::permission("The terminal session is not authorized")
                })?;
                if owner != &caller.instance_id && caller.role != "admin" {
                    return Err(KernelError::permission(
                        "The terminal session is not authorized",
                    ));
                }
                if operation == "close" {
                    self.terminals.remove(id);
                }
                Ok(json!({"sessionId": id, "operation": operation}))
            }
            _ => Err(KernelError::permission("Operation is not authorized")),
        }
    }
}
