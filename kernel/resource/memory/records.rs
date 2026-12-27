use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

pub const STATES: [&str; 5] = ["asked", "continue", "resulted", "rejected", "answered"];
pub const RESIDENT: [&str; 3] = ["resident", "cold", "pinned"];
pub fn class_of(kind: &str) -> Result<&'static str> {
    match kind {
        "user" | "model" => Ok("message"),
        "tool" => Ok("artifact"),
        "other" => Ok("task"),
        _ => Err(KernelError::value(format!("Unknown memory: {kind}"))),
    }
}
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct TraceMeta {
    #[serde(default)]
    pub pid: i64,
    #[serde(default)]
    pub instance_id: String,
    #[serde(default)]
    pub task_id: String,
    #[serde(default)]
    pub request_id: String,
    #[serde(default)]
    pub kernel_epoch: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MemoryRow {
    pub real: String,
    #[serde(rename = "class", alias = "class_name")]
    pub class_name: String,
    pub kind: String,
    pub content: String,
    pub time: String,
    pub seq: u64,
    #[serde(default)]
    pub state: String,
    #[serde(default)]
    pub tokens: usize,
    #[serde(default = "one", skip_serializing)]
    pub version: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub trace: Option<TraceMeta>,
}
fn one() -> u64 {
    1
}
impl MemoryRow {
    pub fn view(&self, address: &str, name: &str) -> Value {
        let mut row = json!({"address":address,"real":self.real,"name":name,"kind":self.kind,"content":self.content,"time":self.time,"seq":self.seq,"version":self.version});
        if let Some(t) = &self.trace {
            row["turn_id"] = json!(t.request_id);
        }
        if !self.state.is_empty() {
            row["state"] = json!(self.state);
        }
        row
    }
}
#[derive(Debug, Clone)]
pub struct PageTableEntry {
    pub pid: String,
    pub resource_id: String,
    pub class_name: String,
    pub position: usize,
    pub real: String,
    pub resident: String,
    pub version: u64,
    pub last_access: u64,
}
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct PromptFootprint {
    pub context_limit: usize,
    pub system_tokens: usize,
    pub message_tokens: usize,
    pub action_tokens: usize,
    pub read_tokens: usize,
    pub output_reserve: usize,
    pub safety_margin: usize,
}
impl PromptFootprint {
    pub fn used(&self) -> usize {
        self.system_tokens + self.message_tokens + self.action_tokens + self.read_tokens
    }
    pub fn available(&self) -> i128 {
        self.context_limit as i128
            - self.used() as i128
            - self.output_reserve as i128
            - self.safety_margin as i128
    }
    pub fn over_hard_limit(&self) -> bool {
        self.context_limit > 0 && self.available() < 0
    }
}
