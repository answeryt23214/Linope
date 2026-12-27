use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Link {
    pub relation: String,
    pub resource_id: String,
    pub handle: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub method: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub params_json: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub href: String,
}
impl Link {
    pub fn new(relation: &str, resource: &str, handle: &str) -> Self {
        Self {
            relation: relation.into(),
            resource_id: resource.into(),
            handle: handle.into(),
            method: String::new(),
            params_json: String::new(),
            href: String::new(),
        }
    }
    pub fn rpc(
        relation: &str,
        resource: &str,
        handle: &str,
        method: &str,
        params_json: &str,
        href: &str,
    ) -> Self {
        Self {
            relation: relation.into(),
            resource_id: resource.into(),
            handle: handle.into(),
            method: method.into(),
            params_json: params_json.into(),
            href: href.into(),
        }
    }
    pub fn validate(&self) -> Result<()> {
        if self.relation.is_empty() || self.resource_id.is_empty() {
            return Err(KernelError::value(
                "link relation and resource id are required",
            ));
        }
        Ok(())
    }
    pub fn can_follow(&self) -> bool {
        !self.handle.is_empty()
    }
}
