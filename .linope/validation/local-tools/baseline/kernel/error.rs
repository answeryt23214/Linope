use crate::Object;
use serde::{Deserialize, Serialize};
use std::fmt;

pub type Result<T> = std::result::Result<T, KernelError>;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct KernelError {
    pub code: String,
    pub message: String,
    #[serde(default)]
    pub details: Object,
}

impl KernelError {
    pub fn new(code: &str, message: impl Into<String>) -> Self {
        Self {
            code: code.into(),
            message: message.into(),
            details: Object::new(),
        }
    }
    pub fn value(message: impl Into<String>) -> Self {
        Self::new("ValueError", message)
    }
    pub fn runtime(message: impl Into<String>) -> Self {
        Self::new("RuntimeError", message)
    }
    pub fn permission(message: impl Into<String>) -> Self {
        Self::new("PermissionError", message)
    }
}
impl fmt::Display for KernelError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}
impl std::error::Error for KernelError {}
impl From<std::io::Error> for KernelError {
    fn from(error: std::io::Error) -> Self {
        Self::new("OSError", error.to_string())
    }
}
impl From<serde_json::Error> for KernelError {
    fn from(error: serde_json::Error) -> Self {
        Self::new("ValueError", error.to_string())
    }
}
