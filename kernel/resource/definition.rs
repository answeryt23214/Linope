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
    pub required: bool,
    pub share_mode: ResourceShareMode,
    pub resource_id: String,
}
impl ResourceDefinition {
    pub fn new(kind: impl Into<String>) -> Self {
        Self {
            kind: kind.into(),
            required: true,
            share_mode: ResourceShareMode::Exclusive,
            resource_id: String::new(),
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq)]
pub struct ResourceGrant {
    pub resource_id: String,
    pub kind: String,
    pub handle: String,
    pub metadata: Object,
    pub call_params: Object,
    pub share_mode: ResourceShareMode,
}
impl ResourceGrant {
    /// The child does not receive entity identifiers or lease metadata.
    pub fn process_payload(&self) -> Value {
        json!({"handle": self.handle, "kind": self.kind, "call_params": self.call_params})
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
        .map(|grant| {
            if by_id {
                &grant.resource_id
            } else {
                &grant.kind
            }
        })
        .collect();
    if keys.len() != grants.len() {
        return Err(KernelError::value(if by_id {
            "Resource grants must have unique resource ids"
        } else {
            "Resource grants must have unique kinds"
        }));
    }
    for need in requirements {
        let key = if by_id { &need.resource_id } else { &need.kind };
        let grant = grants.iter().find(|grant| {
            if by_id {
                grant.resource_id == *key
            } else {
                grant.kind == *key
            }
        });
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
        .map(|need| if by_id { &need.resource_id } else { &need.kind })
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
