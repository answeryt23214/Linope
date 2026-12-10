use crate::resource::{definition::ResourceDefinition, resource_contract::ResourceRegistry};
use crate::scheduler::memory_space::CLASSES;
use crate::{KernelError, Object, Result};
use serde::{Deserialize, Serialize};
use serde_json::json;

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct ResourceClaim {
    pub kind: String,
    #[serde(default)]
    pub identity: Object,
    #[serde(default)]
    pub call_params: Object,
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ProcessDeclaration {
    pub capability: String,
    #[serde(default)]
    pub resources: Vec<ResourceClaim>,
    #[serde(default)]
    pub settings: Object,
}
impl ProcessDeclaration {
    pub fn resource_definitions(&self) -> Vec<ResourceDefinition> {
        self.resources
            .iter()
            .map(|claim| ResourceDefinition::new(&claim.kind))
            .collect()
    }
    pub fn stamp_memory_scope(&mut self, changes: &[(String, String)]) -> Result<()> {
        let Some((_, scope)) = changes
            .iter()
            .rev()
            .find(|(name, value)| name == "scope" && !value.trim().is_empty())
        else {
            return Ok(());
        };
        let scope = scope.trim();
        if scope == "." || scope.contains("..") || scope.contains(['/', '\\']) {
            return Err(KernelError::value(format!("Bad memory scope: {scope}")));
        }
        if !self.resources.iter().any(|claim| claim.kind == "memory") {
            return Err(KernelError::value("scope requires a memory claim"));
        }
        for claim in &mut self.resources {
            if claim.kind == "memory" {
                claim.identity.insert("scope".into(), json!(scope));
            }
        }
        Ok(())
    }
    pub fn stamp_memory_space(&mut self, changes: &[(String, String)]) -> Result<()> {
        let Some((_, space)) = changes
            .iter()
            .rev()
            .find(|(name, value)| name == "space" && !value.trim().is_empty())
        else {
            return Ok(());
        };
        let space = space.trim();
        for class in space.replace(' ', "").split(',') {
            if !CLASSES.contains(&class) {
                return Err(KernelError::value(format!(
                    "Unknown memory class: {}",
                    if class.is_empty() { space } else { class }
                )));
            }
        }
        for claim in &mut self.resources {
            if claim.kind == "memory" {
                claim.call_params.insert("space".into(), json!(space));
            }
        }
        Ok(())
    }
    pub fn append_chosen(&mut self, chosen: &[String], registry: &ResourceRegistry) -> Result<()> {
        let mut resources = self.resources.clone();
        for raw in chosen {
            let (kind, value) = raw
                .split_once('=')
                .ok_or_else(|| KernelError::value("Missing identity"))?;
            let (kind, value) = (kind.trim(), value.trim());
            if kind.is_empty() || value.is_empty() {
                return Err(KernelError::value("Missing identity"));
            }
            if resources.iter().any(|claim| claim.kind == kind) {
                return Err(KernelError::value(format!(
                    "Cannot change the default resource: {kind}"
                )));
            }
            let contract = registry.require(kind)?;
            if contract.required_identity_keys.len() != 1 {
                return Err(KernelError::value(format!(
                    "{kind} is missing identity: {}",
                    contract.required_identity_keys.join(", ")
                )));
            }
            resources.push(ResourceClaim {
                kind: kind.into(),
                identity: [(contract.required_identity_keys[0].clone(), json!(value))]
                    .into_iter()
                    .collect(),
                call_params: Object::new(),
            });
        }
        self.resources = resources;
        Ok(())
    }
}
