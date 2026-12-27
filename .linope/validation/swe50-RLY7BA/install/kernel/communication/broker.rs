//! Request correlation, cancellation, and delegated handles.
use crate::trace::context::ExecutionContext;
use crate::{KernelError, Result};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone)]
pub struct Inflight {
    pub authorization_path: Option<String>,
    pub write_target: Option<std::path::PathBuf>,
    pub started: std::time::Instant,
    pub tokens: usize,
    pub child_request_id: String,
    pub parent_request_id: String,
    pub caller_connection: String,
    pub caller_rpc: Option<Value>,
    pub caller: ExecutionContext,
    pub target: ExecutionContext,
    pub target_instance: String,
}
#[derive(Debug, Default)]
pub struct Broker {
    pub busy: BTreeSet<String>,
    pub cancelled: BTreeSet<String>,
    pub delegations: BTreeMap<String, Delegation>,
    pub inflight: BTreeMap<String, Inflight>,
    pub results: BTreeMap<(String, String), Value>,
    pub owners: BTreeMap<String, String>,
}
#[derive(Debug, Clone)]
pub struct Delegation {
    pub id: String,
    pub caller: String,
    pub operation: String,
    pub handle: String,
    pub used: bool,
}
impl Broker {
    pub fn begin(&mut self, instance: &str) -> Result<()> {
        if instance.is_empty() {
            return Ok(());
        }
        if !self.busy.insert(instance.to_string()) {
            return Err(KernelError::runtime(
                "Reentrant call on a busy serial instance",
            ));
        }
        Ok(())
    }
    pub fn end(&mut self, instance: &str) {
        self.busy.remove(instance);
    }
    pub fn cancel(&mut self, request_id: &str) {
        if !request_id.is_empty() {
            self.cancelled.insert(request_id.to_string());
        }
    }
    pub fn is_cancelled(&self, request_id: &str) -> bool {
        self.cancelled.contains(request_id)
    }
    pub fn delegate(&mut self, caller: &str, handle: &str, operation: &str) -> Delegation {
        let id = format!("deleg-{caller}-{handle}-{operation}");
        let delegation = Delegation {
            id: id.clone(),
            caller: caller.into(),
            operation: operation.into(),
            handle: handle.into(),
            used: false,
        };
        self.delegations.insert(id, delegation.clone());
        delegation
    }
    pub fn use_delegation(&mut self, id: &str, operation: &str) -> Result<Delegation> {
        let delegation = self
            .delegations
            .get_mut(id)
            .ok_or_else(|| KernelError::permission("The delegation is not valid"))?;
        if delegation.used || delegation.operation != operation {
            return Err(KernelError::permission("The delegation is not valid"));
        }
        delegation.used = true;
        Ok(delegation.clone())
    }
}
