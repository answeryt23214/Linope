//! Version-one host facts. Presentation remains outside the kernel.

use crate::Object;
use serde::{Deserialize, Serialize};
use std::sync::Mutex;

pub const PROTOCOL_VERSION: u8 = 1;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct KernelEvent {
    pub version: u8,
    pub kind: String,
    pub seq: u64,
    pub data: Object,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub request_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub turn_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pid: Option<i64>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub instance_id: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub task_id: String,
}
impl KernelEvent {
    pub fn new(kind: impl Into<String>, data: Object) -> Self {
        Self {
            version: PROTOCOL_VERSION,
            kind: kind.into(),
            seq: 0,
            data,
            request_id: String::new(),
            turn_id: String::new(),
            pid: None,
            instance_id: String::new(),
            task_id: String::new(),
        }
    }
    pub fn stamp_execution(&mut self, context: &crate::trace::context::ExecutionContext) {
        self.pid = Some(context.pid);
        self.instance_id = context.instance_id.clone();
        self.task_id = context.task_id.clone();
        self.request_id = context.request_id.clone();
        self.turn_id = context.task_id.clone();
    }
}

pub trait EventSink: Send + Sync {
    fn emit(&self, event: KernelEvent);
}
#[derive(Default)]
pub struct NullEventSink;
impl EventSink for NullEventSink {
    fn emit(&self, _: KernelEvent) {}
}

#[derive(Default)]
pub struct CollectingEventSink(Mutex<Vec<KernelEvent>>);
impl CollectingEventSink {
    pub fn events(&self) -> Vec<KernelEvent> {
        self.0.lock().expect("event sink poisoned").clone()
    }
    pub fn take(&self) -> Vec<KernelEvent> {
        std::mem::take(&mut *self.0.lock().expect("event sink poisoned"))
    }
}
impl EventSink for CollectingEventSink {
    fn emit(&self, event: KernelEvent) {
        self.0.lock().expect("event sink poisoned").push(event);
    }
}
