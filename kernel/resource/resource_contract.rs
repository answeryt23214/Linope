use crate::{KernelError, Object, Result};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::sync::Arc;

pub type Open = Arc<dyn Fn(&Object) -> Result<Object> + Send + Sync>;
pub type Close = Arc<dyn Fn(&Object, Option<&Object>) -> Result<()> + Send + Sync>;

#[derive(Clone)]
pub struct ResourceContract {
    pub name: String,
    pub required_identity_keys: Vec<String>,
    pub allow_shared: bool,
    pub operations: Vec<String>,
    pub open: Option<Open>,
    pub close: Option<Close>,
}
impl ResourceContract {
    pub fn new(name: &str, keys: &[&str]) -> Self {
        Self {
            name: name.into(),
            required_identity_keys: keys.iter().map(|s| (*s).into()).collect(),
            allow_shared: true,
            operations: Vec::new(),
            open: None,
            close: None,
        }
    }
    pub fn with_operations(mut self, operations: &[&str]) -> Self {
        self.operations = operations.iter().map(|item| (*item).into()).collect();
        self
    }
}

pub struct ResourceRegistry {
    contracts: BTreeMap<String, ResourceContract>,
}
impl Default for ResourceRegistry {
    fn default() -> Self {
        let mut registry = Self {
            contracts: BTreeMap::new(),
        };
        for (name, key, operations) in [
            (
                "memory",
                "scope",
                &["read", "append", "update", "delete"][..],
            ),
            ("tool", "id", &["discover", "call"][..]),
            ("sandbox", "root", &["resolve"][..]),
            ("network", "channel", &["send", "receive", "subscribe"][..]),
            (
                "file",
                "root",
                &["read", "write", "list", "stat", "mkdir"][..],
            ),
            ("secret", "name", &["resolve"][..]),
            ("model", "id", &["discover", "call"][..]),
            ("process", "id", &["view", "start", "stop"][..]),
            ("terminal", "id", &["open", "read", "send", "close"][..]),
        ] {
            let mut contract = ResourceContract::new(name, &[key]).with_operations(operations);
            if name == "memory" {
                contract.open = Some(Arc::new(|identity| {
                    Ok(super::memory::state::open_state(identity))
                }));
            }
            registry
                .register(contract, false)
                .expect("distinct builtins");
        }
        registry
    }
}
impl ResourceRegistry {
    pub fn register(&mut self, contract: ResourceContract, replace: bool) -> Result<()> {
        if contract.name.is_empty() {
            return Err(KernelError::value("Resource name must not be empty"));
        }
        if self.contracts.contains_key(&contract.name) && !replace {
            return Err(KernelError::value(format!(
                "Resource already registered: {}",
                contract.name
            )));
        }
        self.contracts.insert(contract.name.clone(), contract);
        Ok(())
    }
    pub fn unregister(&mut self, name: &str) {
        self.contracts.remove(name);
    }
    pub fn known(&self, name: &str) -> bool {
        self.contracts.contains_key(name)
    }
    pub fn names(&self) -> Vec<String> {
        self.contracts.keys().cloned().collect()
    }
    pub fn require(&self, kind: &str) -> Result<&ResourceContract> {
        self.contracts
            .get(kind)
            .ok_or_else(|| KernelError::value(format!("Unknown resource: {kind}")))
    }
    pub fn validate_claim(&self, kind: &str, identity: &Object, shared: bool) -> Result<()> {
        let contract = self.require(kind)?;
        let missing: Vec<_> = contract
            .required_identity_keys
            .iter()
            .filter(|key| !identity.get(*key).is_some_and(identity_present))
            .map(String::as_str)
            .collect();
        if !missing.is_empty() {
            return Err(KernelError::value(format!(
                "{} is missing identity: {}",
                contract.name,
                missing.join(", ")
            )));
        }
        if shared && !contract.allow_shared {
            return Err(KernelError::value(format!(
                "{} cannot be shared",
                contract.name
            )));
        }
        Ok(())
    }
    pub fn validate_operation(&self, kind: &str, operation: &str) -> Result<()> {
        let contract = self.require(kind)?;
        if operation.is_empty() || !contract.operations.iter().any(|item| item == operation) {
            return Err(KernelError::permission(format!(
                "Operation is not declared for {kind}: {operation}"
            )));
        }
        Ok(())
    }
    pub fn open_entity(&self, kind: &str, identity: &Object) -> Result<Object> {
        let contract = self.require(kind)?;
        match &contract.open {
            Some(open) => open(identity),
            None => Ok(json!({"loaded":true,"kind":kind,"identity":identity})
                .as_object()
                .unwrap()
                .clone()),
        }
    }
    pub fn close_entity(
        &self,
        kind: &str,
        identity: &Object,
        state: Option<&Object>,
    ) -> Result<()> {
        if let Some(close) = &self.require(kind)?.close {
            close(identity, state)?;
        }
        Ok(())
    }
}

fn identity_present(value: &Value) -> bool {
    match value {
        Value::Null | Value::Bool(false) => false,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.trim().is_empty(),
        Value::Array(values) => !values.is_empty(),
        Value::Object(values) => !values.is_empty(),
        _ => true,
    }
}
