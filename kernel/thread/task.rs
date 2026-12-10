//! A process leader and its sibling threads are the same logical task type.

use crate::Object;
use crate::command::events::{EventSink, KernelEvent, NullEventSink};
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
            sink,
        }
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
        let mut event = KernelEvent::new(
            "task.step",
            json!({
                "task_id": self.id, "leader": self.leader,
                "pc": self.program_counter, "registers": delivered,
            })
            .as_object()
            .unwrap()
            .clone(),
        );
        event.pid = (self.pid != 0).then_some(self.pid);
        event.turn_id = self.id.clone();
        self.sink.emit(event);
    }
}

pub struct ThreadTable {
    pub pid: i64,
    seq: u64,
    turn_seq: u64,
    items: Vec<Task>,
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
        self.items.iter().find(|item| item.id == id)
    }
    pub fn get_mut(&mut self, id: &str) -> Option<&mut Task> {
        self.items.iter_mut().find(|item| item.id == id)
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
        if let Some(index) = self.items.iter().position(|task| task.id == ident) {
            self.items[index].move_to(pc, registers);
            return &mut self.items[index];
        }
        let mut task = Task::new(ident, self.pid, self.sink.clone());
        task.move_to(pc, registers);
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
    pub fn clear(&mut self) {
        self.items.clear();
    }
}
