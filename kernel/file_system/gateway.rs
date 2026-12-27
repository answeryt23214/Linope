//! Bind an authenticated session to one execution. Request ids are not a new trace id.

use crate::trace::context::{CallLink, ExecutionContext};
use crate::{KernelError, Result};
use std::collections::BTreeMap;

pub fn request_id_for(
    owners: &mut BTreeMap<String, String>,
    instance_id: &str,
    given: &str,
) -> Result<String> {
    if given.is_empty() {
        return Ok(format!("req_{}", crate::resource::lease::random_hex(8)));
    }
    if let Some(owner) = owners.get(given) {
        if owner != instance_id {
            return Err(KernelError::permission(
                "The request belongs to another instance",
            ));
        }
        return Ok(given.to_string());
    }
    owners.insert(given.to_string(), instance_id.to_string());
    Ok(given.to_string())
}

pub fn execution_for(
    pid: i64,
    instance_id: &str,
    task_id: &str,
    request_id: &str,
    kernel_epoch: &str,
    caller: Option<CallLink>,
) -> ExecutionContext {
    let mut context = ExecutionContext::new(
        pid,
        instance_id,
        if task_id.is_empty() {
            pid.to_string()
        } else {
            task_id.to_string()
        },
        request_id,
        kernel_epoch,
    );
    context.caller = caller;
    context
}

pub fn accept_record(message: &super::message::FileMessage) -> Result<()> {
    message.validate_envelope()
}

pub fn cached_result<'a>(
    results: &'a BTreeMap<(String, String), serde_json::Value>,
    instance_id: &str,
    request_id: &str,
) -> Option<&'a serde_json::Value> {
    results.get(&(instance_id.to_string(), request_id.to_string()))
}
