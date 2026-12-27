//! Execution identity carried with a task. There is no separate trace id.

use crate::resource::memory::records::TraceMeta;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct CallLink {
    pub pid: i64,
    pub instance_id: String,
    pub task_id: String,
    pub request_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ExecutionContext {
    pub pid: i64,
    pub instance_id: String,
    pub task_id: String,
    pub request_id: String,
    pub kernel_epoch: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub caller: Option<CallLink>,
}

impl ExecutionContext {
    pub fn new(
        pid: i64,
        instance_id: impl Into<String>,
        task_id: impl Into<String>,
        request_id: impl Into<String>,
        kernel_epoch: impl Into<String>,
    ) -> Self {
        Self {
            pid,
            instance_id: instance_id.into(),
            task_id: task_id.into(),
            request_id: request_id.into(),
            kernel_epoch: kernel_epoch.into(),
            caller: None,
        }
    }

    pub fn trace_meta(&self) -> TraceMeta {
        TraceMeta {
            pid: self.pid,
            instance_id: self.instance_id.clone(),
            task_id: self.task_id.clone(),
            request_id: self.request_id.clone(),
            kernel_epoch: self.kernel_epoch.clone(),
        }
    }

    pub fn link(&self) -> CallLink {
        CallLink {
            pid: self.pid,
            instance_id: self.instance_id.clone(),
            task_id: self.task_id.clone(),
            request_id: self.request_id.clone(),
        }
    }
}
