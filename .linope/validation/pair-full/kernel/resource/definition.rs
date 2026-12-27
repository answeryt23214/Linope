use crate::{KernelError, Object, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::BTreeSet;

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ResourceShareMode {
    #[default]
    Exclusive,
    Shared,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResourceDefinition {
    pub kind: String,
    pub alias: String,
    pub required: bool,
    pub share_mode: ResourceShareMode,
    pub resource_id: String,
    pub operations: Vec<String>,
    pub constraints: Object,
}
impl ResourceDefinition {
    pub fn new(kind: impl Into<String>) -> Self {
        Self {
            kind: kind.into(),
            alias: String::new(),
            required: true,
            share_mode: ResourceShareMode::Exclusive,
            resource_id: String::new(),
            operations: Vec::new(),
            constraints: Object::new(),
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct ResourceGrant {
    pub resource_id: String,
    pub kind: String,
    pub alias: String,
    pub handle: String,
    pub metadata: Object,
    pub call_params: Object,
    pub share_mode: ResourceShareMode,
    pub operations: Vec<String>,
    pub constraints: Object,
    pub policy_version: u64,
    pub instance_id: String,
    pub generation: u64,
}
impl ResourceGrant {
    /// The child receives its alias, handle, and allowed operations, not the entity id.
    pub fn process_payload(&self) -> Value {
        json!({
            "handle": self.handle,
            "kind": self.kind,
            "alias": self.alias,
            "operations": self.operations,
            "call_params": self.call_params
        })
    }
    pub fn allows(&self, operation: &str) -> bool {
        self.operations.iter().any(|item| item == operation)
    }
    pub fn identity(&self) -> Object {
        self.metadata
            .get("identity")
            .and_then(Value::as_object)
            .cloned()
            .unwrap_or_default()
    }
}

pub fn validate_grants(
    requirements: &[ResourceDefinition],
    grants: &[ResourceGrant],
) -> Result<()> {
    let handles: BTreeSet<_> = grants.iter().map(|grant| &grant.handle).collect();
    if handles.len() != grants.len() {
        return Err(KernelError::value(
            "Resource grants must have unique handles",
        ));
    }
    let by_id = requirements.iter().any(|item| !item.resource_id.is_empty());
    let keys: BTreeSet<_> = grants
        .iter()
        .map(|grant| grant_slot(grant, by_id))
        .collect();
    if keys.len() != grants.len() {
        return Err(KernelError::value(if by_id {
            "Resource grants must have unique resource ids"
        } else {
            "Resource grants must have unique kinds"
        }));
    }
    for need in requirements {
        let key = need_slot(need, by_id);
        let grant = grants.iter().find(|grant| grant_slot(grant, by_id) == key);
        match grant {
            None if need.required => {
                return Err(KernelError::value(format!(
                    "Missing required resource grant: {key}"
                )));
            }
            Some(grant) if by_id && grant.kind != need.kind => {
                return Err(KernelError::new(
                    "TypeError",
                    format!("Resource '{key}' expects {}, got {}", need.kind, grant.kind),
                ));
            }
            _ => {}
        }
    }
    let allowed: BTreeSet<_> = requirements
        .iter()
        .map(|need| need_slot(need, by_id))
        .collect();
    let unknown: Vec<_> = keys.difference(&allowed).map(|key| key.as_str()).collect();
    if !unknown.is_empty() {
        return Err(KernelError::value(format!(
            "Capability received undeclared resources: {}",
            unknown.join(", ")
        )));
    }
    Ok(())
}

fn grant_slot(grant: &ResourceGrant, by_id: bool) -> String {
    if by_id {
        grant.resource_id.clone()
    } else {
        slot(&grant.kind, &grant.alias)
    }
}
fn need_slot(need: &ResourceDefinition, by_id: bool) -> String {
    if by_id {
        need.resource_id.clone()
    } else {
        slot(&need.kind, &need.alias)
    }
}
pub fn slot(kind: &str, alias: &str) -> String {
    if alias.is_empty() {
        kind.to_string()
    } else {
        format!("{kind}#{alias}")
    }
}
