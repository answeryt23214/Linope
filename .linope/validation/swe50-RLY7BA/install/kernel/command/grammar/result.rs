use crate::KernelError;
use serde_json::{Value, json};

#[derive(Debug, Clone, Default)]
pub struct CommandResult {
    pub value: Value,
    pub error: Option<KernelError>,
}
impl CommandResult {
    pub fn ok(&self) -> bool {
        self.error.is_none()
    }
    pub fn payload(&self) -> Value {
        match &self.error {
            Some(error) => json!({"ok": false, "error": error}),
            None => json!({"ok": true, "value": self.value}),
        }
    }
}
