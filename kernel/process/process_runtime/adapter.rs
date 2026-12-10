use crate::Result;
use serde_json::Value;
pub trait CapabilityAdapter: Send {
    fn initialize(&mut self, activation: &Value) -> Result<()>;
    fn handle(&mut self, request: &Value) -> Result<Value>;
    fn shutdown(&mut self) -> Result<()>;
}
