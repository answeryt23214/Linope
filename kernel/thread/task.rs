//! A process leader and its sibling threads are the same logical task type.

use crate::Object;
use crate::communication::events::{EventSink, KernelEvent, NullEventSink};
use crate::trace::context::ExecutionContext;
use serde_json::{Value, json};
use std::sync::Arc;

#[derive(Clone)]
pub struct Task {
    pub id: String,
    pub pid: i64,
    pub tgid: i64,
    pub leader: bool,
    pub program_counter: String,
    pub registers: Object,
    pub state: String,
    pub execution: Option<ExecutionContext>,
    sink: Arc<dyn EventSink>,
}
impl Task {
    fn new(id: String, pid: i64, sink: Arc<dyn EventSink>) -> Self {
        Self {
            leader: id == pid.to_string(),
            id,
            pid,
            tgid: pid,
            program_counter: "idle".into(),
            registers: Object::new(),
            state: "idle".into(),
            execution: None,
            sink,
        }
    }
    pub fn bind_execution(&mut self, context: ExecutionContext) {
        self.execution = Some(context);
        self.publish_step();
    }
    pub fn clear_execution(&mut self) {
        self.execution = None;
    }
    pub fn move_to(&mut self, pc: &str, registers: Object) {
        self.program_counter = if pc.is_empty() { "idle" } else { pc }.into();
        let state = match self.program_counter.as_str() {
            "idle" => "idle",
            "ask_model" | "answer" => "ready",
            "using_model" => "using_model",
            "wait_tool" | "wait_helpers" => "waiting",
            "done" => "done",
            _ => &self.state,
        };
        self.state = state.into();
        self.registers.extend(registers);
        self.publish_step();
    }
    pub fn land(&mut self, result: Value, pc: &str, mut items: Object) {
        items.insert("result".into(), result);
        let error = items
            .get("error")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned();
        items.insert("error".into(), json!(error));
        self.move_to(pc, items);
    }
    pub fn publish_step(&self) {
        let mut delivered = self.registers.clone();
        if let Some(Value::String(command)) = delivered.get_mut("command") {
            let head = command
                .split_once(" -- ")
                .map_or(command.as_str(), |(head, _)| head);
            let parts = shlex::split(head)
                .unwrap_or_else(|| head.split_whitespace().map(str::to_owned).collect());
            if parts.first().map(String::as_str) == Some("model")
                && parts.get(1).map(String::as_str) == Some("run")
            {
                *command = "让模型看当前这句话".into();
            }
        }
        let mut data = json!({
            "task_id": self.id, "leader": self.leader,
            "pc": self.program_counter, "registers": delivered,
        });
        if let Some(context) = &self.execution {
            data["instance_id"] = json!(context.instance_id);
            data["request_id"] = json!(context.request_id);
            data["pid"] = json!(context.pid);
        }
        let mut event = KernelEvent::new("task.step", data.as_object().unwrap().clone());
        event.pid = (self.pid != 0).then_some(self.pid);
        event.turn_id = self.id.clone();
        event.task_id = self.id.clone();
        if let Some(context) = &self.execution {
            event.stamp_execution(context);
            event.task_id = self.id.clone();
            event.turn_id = self.id.clone();
        }
        self.sink.emit(event);
    }
}

pub struct ThreadTable {
    pub pid: i64,
    seq: u64,
    turn_seq: u64,
    items: Vec<Task>,
    indices: std::collections::BTreeMap<String, usize>,
    sink: Arc<dyn EventSink>,
}
impl ThreadTable {
    pub fn new(pid: i64) -> Self {
        Self::with_sink(pid, Arc::new(NullEventSink))
    }
    pub fn with_sink(pid: i64, sink: Arc<dyn EventSink>) -> Self {
        let mut table = Self {
            pid,
            seq: 1,
            turn_seq: 0,
            items: Vec::new(),
            indices: Default::default(),
            sink,
        };
        table.open(Some(&pid.to_string()), Object::new(), "idle");
        table
    }
    pub fn first(&self) -> &Task {
        &self.items[0]
    }
    pub fn first_mut(&mut self) -> &mut Task {
        &mut self.items[0]
    }
    pub fn get(&self, id: &str) -> Option<&Task> {
        self.items.get(*self.indices.get(id)?)
    }
    pub fn get_mut(&mut self, id: &str) -> Option<&mut Task> {
        self.items.get_mut(*self.indices.get(id)?)
    }
    pub fn threads(&self) -> &[Task] {
        &self.items
    }
    pub fn open(&mut self, id: Option<&str>, registers: Object, pc: &str) -> &mut Task {
        let ident = match id.filter(|id| !id.is_empty()) {
            Some(id) => id.to_owned(),
            None => {
                self.seq += 1;
                format!("{}.{}", self.pid, self.seq)
            }
        };
        if ident != self.pid.to_string()
            && let Some(number) = ident
                .rsplit('.')
                .next()
                .and_then(|part| part.parse::<u64>().ok())
        {
            self.seq = self.seq.max(number);
        }
        if let Some(&index) = self.indices.get(&ident) {
            self.items[index].move_to(pc, registers);
            return &mut self.items[index];
        }
        let mut task = Task::new(ident, self.pid, self.sink.clone());
        task.move_to(pc, registers);
        self.indices.insert(task.id.clone(), self.items.len());
        self.items.push(task);
        self.items.last_mut().unwrap()
    }
    pub fn open_turn(&mut self, registers: Object) -> &mut Task {
        self.turn_seq += 1;
        self.open(
            Some(&format!("{}.t{}", self.pid, self.turn_seq)),
            registers,
            "ask_model",
        )
    }
    pub fn note_arrival(&mut self, body: &str) -> &mut Task {
        let task = self.first_mut();
        if !body.is_empty() {
            task.registers.insert("question".into(), json!(body));
        }
        if matches!(task.program_counter.as_str(), "" | "idle" | "done") {
            task.move_to("ask_model", Object::new());
        } else if !body.is_empty() {
            task.publish_step();
        }
        task
    }
    pub fn bind_execution(&mut self, mut context: ExecutionContext) {
        if context.task_id.is_empty() {
            context.task_id = self.first().id.clone();
        }
        let task_id = context.task_id.clone();
        if self.get(&task_id).is_none() {
            self.open(Some(&task_id), Object::new(), "idle");
        }
        if let Some(task) = self.get_mut(&task_id) {
            task.bind_execution(context);
        }
    }
    pub fn clear_execution(&mut self, task_id: &str) {
        if let Some(task) = self.get_mut(task_id) {
            task.clear_execution();
        }
    }
    pub fn start_request(&mut self, question: Value) -> String {
        let registers = json!({"question":question}).as_object().unwrap().clone();
        if self.first().execution.is_none() {
            let leader = self.first_mut();
            leader.registers.clear();
            leader.move_to("ask_model", registers);
            leader.id.clone()
        } else {
            self.open_turn(registers).id.clone()
        }
    }
    pub fn retire(&mut self, id: &str) {
        let Some(&index) = self.indices.get(id) else {
            return;
        };
        self.items[index].move_to("done", Object::new());
        if index == 0 {
            self.items[0].clear_execution();
            self.items[0].registers.clear();
            self.items[0].move_to("idle", Object::new());
        } else {
            self.indices.remove(id);
            self.items.swap_remove(index);
            if index < self.items.len() {
                self.indices.insert(self.items[index].id.clone(), index);
            }
        }
    }
    pub fn clear(&mut self) {
        self.indices.clear();
        self.items.clear();
    }
}
