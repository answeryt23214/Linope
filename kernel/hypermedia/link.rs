use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Link {
    pub relation: String,
    pub resource_id: String,
    pub handle: String,
}
impl Link {
    pub fn new(relation: &str, resource: &str, handle: &str) -> Self {
        Self {
            relation: relation.into(),
            resource_id: resource.into(),
            handle: handle.into(),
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
