//! One authorization path for resource visibility, handles, operations, and ranges.
use super::{definition::ResourceGrant, lease::LiveHandle, pool::ResourcePool};
use crate::{
    KernelError, Object, Result,
    process::resource_record::{ProcessResourceBook, RecordStatus},
};
use serde_json::{Value, json};

#[derive(Debug, Clone)]
pub struct Caller {
    pub pid: i64,
    pub instance_id: String,
    pub generation: u64,
    pub kernel_epoch: String,
    pub policy_version: u64,
}
#[derive(Debug, Clone)]
pub struct ResourceViewEntry {
    pub alias: String,
    pub kind: String,
    pub handle: String,
    pub operations: Vec<String>,
}
#[derive(Debug, Clone)]
pub struct ProcessResourceView {
    pub instance_id: String,
    pub generation: u64,
    pub entries: Vec<ResourceViewEntry>,
}
impl ProcessResourceView {
    pub fn from_grants(instance_id: &str, generation: u64, grants: &[ResourceGrant]) -> Self {
        Self {
            instance_id: instance_id.into(),
            generation,
            entries: grants
                .iter()
                .map(|grant| ResourceViewEntry {
                    alias: if grant.alias.is_empty() {
                        grant.kind.clone()
                    } else {
                        grant.alias.clone()
                    },
                    kind: grant.kind.clone(),
                    handle: grant.handle.clone(),
                    operations: grant.operations.clone(),
                })
                .collect(),
        }
    }
    pub fn payload(&self) -> Value {
        json!({
            "instance_id": self.instance_id,
            "generation": self.generation,
            "resources": self.entries.iter().map(|entry| json!({
                "alias": entry.alias,
                "kind": entry.kind,
                "handle": entry.handle,
                "operations": entry.operations,
            })).collect::<Vec<_>>()
        })
    }
}

pub struct Decision {
    pub grant: ResourceGrant,
    pub handle: LiveHandle,
}

pub fn plugin_rejected(capability: &str, reason: &str) -> KernelError {
    KernelError::permission(format!(
        "不能使用插件 {capability}，因为 {reason}。本次调用未执行"
    ))
}

pub fn isolated_body(tool_call_id: &str) -> Value {
    json!({
        "isolated": true,
        "message": "结果已隔离",
        "tool_call_id": tool_call_id,
    })
}

/// Drop denied plugin text from the payload that will actually be sent to a model.
pub fn filter_model_input(value: &mut Value, denied: &std::collections::BTreeMap<String, String>) {
    if let Some(messages) = value.get_mut("messages").and_then(Value::as_array_mut) {
        for message in messages.iter_mut() {
            scrub_model_message(message, denied);
        }
    }
    if let Some(nested) = value
        .get_mut("params")
        .and_then(|params| params.get_mut("messages"))
        .and_then(Value::as_array_mut)
    {
        for message in nested.iter_mut() {
            scrub_model_message(message, denied);
        }
    }
    if let Some(tools) = value.get_mut("tools").and_then(Value::as_array_mut) {
        tools.retain(|tool| !tool_denied(tool, denied));
    }
}

fn tool_denied(tool: &Value, denied: &std::collections::BTreeMap<String, String>) -> bool {
    let name = tool["name"]
        .as_str()
        .or_else(|| tool["function"]["name"].as_str())
        .or_else(|| tool["capability"].as_str())
        .unwrap_or("");
    denied.contains_key(name)
}

fn scrub_model_message(message: &mut Value, denied: &std::collections::BTreeMap<String, String>) {
    let role = message["role"].as_str().unwrap_or("");
    if role == "user" || role == "system" || role == "developer" {
        return;
    }
    let names = [
        message["name"].as_str().unwrap_or(""),
        message["producer"]["capability"].as_str().unwrap_or(""),
    ];
    let depends = message["depends_on"]
        .as_array()
        .map(|rows| {
            rows.iter()
                .filter_map(|row| row["capability"].as_str())
                .any(|name| denied.contains_key(name))
        })
        .unwrap_or(false);
    let named = names
        .iter()
        .any(|name| !name.is_empty() && denied.contains_key(*name));
    let plugin_gap = role == "tool"
        && message["producer"].is_null()
        && message["depends_on"].is_null()
        && message["sources"].is_null()
        && message["name"].as_str().unwrap_or("").is_empty();
    if !named && !depends && !plugin_gap {
        return;
    }
    let tool_call_id = message["tool_call_id"].clone();
    message["content"] = if plugin_gap {
        json!("来源缺失，已替换为说明")
    } else {
        json!("结果已隔离")
    };
    if !tool_call_id.is_null() {
        message["tool_call_id"] = tool_call_id;
    }
    if let Some(calls) = message.get_mut("tool_calls").and_then(Value::as_array_mut) {
        for call in calls {
            let name = call["function"]["name"].as_str().unwrap_or("");
            if denied.contains_key(name) {
                call["function"]["arguments"] = json!("{}");
            }
        }
    }
}

pub fn context_action(action: &str) -> Result<()> {
    if super::policy::CONTEXT_ACTIONS.contains(&action) {
        return Ok(());
    }
    Err(KernelError::permission(
        "The context action is not authorized",
    ))
}
pub fn permit_context_lookup(
    role: &str,
    caller_pid: i64,
    caller_instance: &str,
    target_pid: i64,
    target_instance: &str,
) -> Result<()> {
    context_action("search")?;
    if role == "admin" || (caller_pid == 0 && caller_instance == "kernel") {
        return Ok(());
    }
    if caller_pid == target_pid && caller_instance == target_instance {
        return Ok(());
    }
    Err(KernelError::permission("The context is not authorized"))
}
pub fn permit_context_read(
    pool: &ResourcePool,
    role: &str,
    caller_pid: i64,
    resource_id: &str,
) -> Result<()> {
    context_action("read")?;
    if role == "admin" || caller_pid == 0 {
        return Ok(());
    }
    let allowed = pool
        .grants_for(caller_pid)
        .unwrap_or(&[])
        .iter()
        .any(|grant| grant.resource_id == resource_id && grant.allows("read"));
    if allowed {
        return Ok(());
    }
    Err(KernelError::permission("The context is not authorized"))
}
pub fn decide(
    pool: &ResourcePool,
    book: &ProcessResourceBook,
    expected_epoch: &str,
    caller: &Caller,
    handle: &str,
    operation: &str,
    _params: &Object,
) -> Result<Decision> {
    if caller.instance_id.is_empty() || caller.kernel_epoch != expected_epoch {
        return Err(KernelError::permission(
            "The process instance or kernel epoch is no longer valid",
        ));
    }
    let record = book
        .records
        .get(&caller.pid)
        .ok_or_else(|| KernelError::permission("The process instance is not active"))?;
    if record.status != RecordStatus::Ready
        || record.historical
        || record.instance_id != caller.instance_id
        || record.generation != caller.generation
        || record.kernel_epoch != expected_epoch
    {
        return Err(KernelError::permission(
            "The process instance is not active",
        ));
    }
    let live = pool.store.inspect(handle)?;
    if live.pid != caller.pid
        || live.instance_id != caller.instance_id
        || live.generation != caller.generation
    {
        return Err(KernelError::permission(
            "This handle does not belong to this process",
        ));
    }
    if live.operations.is_empty()
        || (live.policy_version != 0 && live.policy_version != caller.policy_version)
    {
        return Err(KernelError::permission(
            "The lease, instance generation, or policy version is no longer valid",
        ));
    }
    let grants = pool.grants_for(caller.pid)?;
    let grant = grants
        .iter()
        .find(|grant| grant.handle == handle)
        .ok_or_else(|| KernelError::permission("The resource is not in the caller view"))?;
    if !grant.allows(operation) {
        return Err(KernelError::permission(format!(
            "Operation is not authorized: {operation}"
        )));
    }
    pool.registry.validate_operation(&grant.kind, operation)?;
    Ok(Decision {
        grant: grant.clone(),
        handle: live,
    })
}

pub fn caller_can(grants: &[ResourceGrant], kind: &str, operation: &str) -> bool {
    grants
        .iter()
        .any(|grant| grant.kind == kind && grant.allows(operation))
}

pub fn visible_grants<'a>(grants: &'a [ResourceGrant], caller: &Caller) -> Vec<&'a ResourceGrant> {
    grants
        .iter()
        .filter(|grant| {
            grant.instance_id == caller.instance_id && grant.generation == caller.generation
        })
        .collect()
}

pub fn same_directory_must_be_shared(left: &str, right: &str, shared: bool) -> Result<()> {
    if !left.is_empty() && left == right && !shared {
        return Err(KernelError::value(
            "This directory is already mapped and must be shared explicitly",
        ));
    }
    Ok(())
}
