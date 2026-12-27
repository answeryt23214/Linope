use crate::{
    Result,
    communication::events::{EventSink, KernelEvent},
    scheduler::model_core::{
        book::{Book, try_key},
        cores::Cores,
    },
    thread::ThreadTable,
    trace::context::ExecutionContext,
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, HashMap, TryReserveError},
    sync::{
        Arc, Mutex,
        mpsc::{self, Receiver, Sender},
    },
};
type Work = Box<dyn FnOnce() + Send>;

pub struct Turn {
    pub key: String,
    pub pid: i64,
    pub body: Value,
    pub line: String,
    pub request_id: String,
    pub core: Option<usize>,
    pub table: Option<Arc<Mutex<ThreadTable>>>,
    pub context: Option<ExecutionContext>,
}
pub struct Completion {
    pub request_id: String,
    pub pid: i64,
    pub line: String,
    pub result: Result<Value>,
    pub context: Option<ExecutionContext>,
}
pub struct Drive {
    pub book: Book,
    pub cores: Arc<Cores>,
    pub turns: HashMap<String, Turn>,
    sender: Sender<(String, Result<Value>)>,
    mailbox: Receiver<(String, Result<Value>)>,
    sink: Arc<dyn EventSink>,
    announced: Vec<usize>,
    workers: BTreeMap<usize, Sender<Work>>,
}
impl Drive {
    pub fn new(cores: Arc<Cores>, sink: Arc<dyn EventSink>) -> Self {
        let (sender, mailbox) = mpsc::channel();
        Self {
            book: Book::default(),
            cores,
            turns: HashMap::new(),
            sender,
            mailbox,
            sink,
            announced: Vec::new(),
            workers: BTreeMap::new(),
        }
    }
    pub fn busy(&self) -> bool {
        !self.turns.is_empty()
    }
    pub fn admit(
        &mut self,
        pid: i64,
        table: Arc<Mutex<ThreadTable>>,
        body: Value,
        line: &str,
        request_id: &str,
    ) -> String {
        self.admit_with(pid, table, body, line, request_id, None)
    }
    pub fn admit_with(
        &mut self,
        pid: i64,
        table: Arc<Mutex<ThreadTable>>,
        body: Value,
        line: &str,
        request_id: &str,
        context: Option<ExecutionContext>,
    ) -> String {
        let inherited = context;
        let request_id = request_id.to_owned();
        let key = {
            let mut table = table.lock().unwrap();
            let leader = table.first().id.clone();
            if self.turns.contains_key(&leader) {
                table
                    .open_turn(json!({"question":body}).as_object().unwrap().clone())
                    .id
                    .clone()
            } else {
                table.note_arrival(body.as_str().unwrap_or("")).id.clone()
            }
        };
        self.book.admit(&key);
        let bound = table.clone();
        self.turns.insert(
            key.clone(),
            Turn {
                key: key.clone(),
                pid,
                table: Some(bound),
                body,
                line: line.into(),
                request_id: request_id.clone(),
                core: None,
                context: inherited.clone(),
            },
        );
        if let Some(mut context) = inherited {
            context.task_id = key.clone();
            context.request_id = request_id;
            if let Some(turn) = self.turns.get_mut(&key) {
                turn.context = Some(context.clone());
            }
            table.lock().unwrap().bind_execution(context);
        }
        key
    }
    // A model invocation only borrows its caller's Task. Runtime owns the
    // whole conversation and resumes the same Task after each invocation.
    pub fn enqueue(&mut self, id: &str, pid: i64, body: Value) -> Result<()> {
        if self.turns.contains_key(id) || self.book.known(id) {
            return Err(crate::KernelError::value("Duplicate model request"));
        }
        self.try_enqueue(id, pid, body)
            .map_err(|_| crate::KernelError::new("MemoryError", "Model queue allocation failed"))
    }
    fn try_enqueue(
        &mut self,
        id: &str,
        pid: i64,
        body: Value,
    ) -> std::result::Result<(), TryReserveError> {
        // Commit only after all key copies and both indexes have space.
        self.turns.try_reserve(1)?;
        let key = try_key(id)?;
        let turn = Turn {
            key: try_key(id)?,
            pid,
            body,
            line: String::new(),
            request_id: try_key(id)?,
            core: None,
            table: None,
            context: None,
        };
        self.book.try_admit(id)?;
        self.turns.insert(key, turn);
        let mut event = KernelEvent::new(
            "model.enqueue",
            json!({"request_id": id, "pid": pid})
                .as_object()
                .unwrap()
                .clone(),
        );
        event.request_id = id.into();
        event.pid = Some(pid);
        self.sink.emit(event);
        Ok(())
    }
    pub fn withdraw(&mut self, id: &str) -> bool {
        if self.book.state(id) != "ready" {
            return false;
        }
        self.book.finish(id);
        let removed = self.turns.remove(id).is_some();
        if removed {
            let mut event = KernelEvent::new(
                "model.withdraw",
                json!({"request_id": id}).as_object().unwrap().clone(),
            );
            event.request_id = id.into();
            self.sink.emit(event);
        }
        if !self.busy() {
            self.workers.clear();
        }
        removed
    }
    pub fn step(&mut self) -> Vec<Completion> {
        self.step_limited(usize::MAX)
    }
    /// `capacity` is the provider's total concurrency, not its free slots.
    /// Even a paused provider (zero) must deliver previous completions.
    pub fn step_limited(&mut self, capacity: usize) -> Vec<Completion> {
        let mut completed = Vec::new();
        while let Ok((key, result)) = self.mailbox.try_recv() {
            if let Some(turn) = self.turns.remove(&key) {
                if let Some(table) = &turn.table {
                    let value = match &result {
                        Ok(value) => {
                            json!(value.as_str().map(str::to_owned).unwrap_or_else(|| {
                                crate::scheduler::access::python_spaced_json(value)
                            }))
                        }
                        Err(error) => json!(error.message),
                    };
                    let mut registers = crate::Object::new();
                    if let Err(error) = &result {
                        registers.insert("error".into(), json!(error.message));
                    }
                    if let Some(task) = table.lock().unwrap().get_mut(&key) {
                        task.land(value, "done", registers);
                        task.clear_execution();
                    }
                }
                self.book.finish(&key);
                let mut event = KernelEvent::new(
                    "model.release",
                    json!({"request_id": turn.request_id, "core": turn.core})
                        .as_object()
                        .unwrap()
                        .clone(),
                );
                event.request_id = turn.request_id.clone();
                event.pid = Some(turn.pid);
                self.sink.emit(event);
                completed.push(Completion {
                    request_id: turn.request_id,
                    pid: turn.pid,
                    line: turn.line,
                    result,
                    context: turn.context,
                });
            }
        }
        let count = self.cores.count();
        if self.busy() {
            self.workers.retain(|core, _| *core < count);
            self.dispatch(capacity);
        } else {
            // Closing the channels releases the per-core threads after a batch.
            self.workers.clear();
        }
        let mut busy = self.book.using_cores();
        busy.sort_unstable();
        if busy != self.announced {
            self.announced = busy.clone();
            let mut event = KernelEvent::new(
                "model.slot",
                json!({
                    "busy": !busy.is_empty(),
                    "core": if busy.len()==1 {Some(busy[0])} else {None},
                    "busy_cores": busy, "count": count, "cores": count
                })
                .as_object()
                .unwrap()
                .clone(),
            );
            event.seq = 0;
            self.sink.emit(event);
        }
        completed
    }
    fn dispatch(&mut self, capacity: usize) {
        if capacity == 0 || self.book.peek_ready().is_none() {
            return;
        }
        let used = self.book.using_cores();
        let mut remaining = capacity.saturating_sub(used.len());
        if remaining == 0 {
            return;
        }
        // Count direct calls too, without double-counting assigned workers
        // whose model may or may not have started running yet.
        let mut free = Vec::new();
        for (core, model) in self.cores.models().into_iter().enumerate() {
            if used.contains(&core) {
                continue;
            }
            if model.busy() {
                remaining = remaining.saturating_sub(1);
            } else {
                free.push((core, model));
            }
        }
        for (core, model) in free.into_iter().take(remaining) {
            let key = loop {
                let Some(key) = self.book.grant(core, None) else {
                    return;
                };
                if self.turns.contains_key(&key) {
                    break key;
                }
                self.book.finish(&key);
            };
            let turn = self.turns.get_mut(&key).unwrap();
            turn.core = Some(core);
            let mut assigned = KernelEvent::new(
                "model.assign",
                json!({"request_id": turn.request_id, "core": core, "pid": turn.pid})
                    .as_object()
                    .unwrap()
                    .clone(),
            );
            assigned.request_id = turn.request_id.clone();
            assigned.pid = Some(turn.pid);
            self.sink.emit(assigned);
            if let Some(table) = &turn.table
                && let Some(task) = table.lock().unwrap().get_mut(&key)
            {
                if let Some(context) = turn.context.clone() {
                    task.bind_execution(context);
                }
                task.move_to("using_model", Default::default());
            }
            let (body, sender, sink, request_id, pid) = (
                turn.body.take(),
                self.sender.clone(),
                self.sink.clone(),
                turn.request_id.clone(),
                turn.pid,
            );
            let notice_request = request_id.clone();
            let worker = match self.workers.entry(core) {
                std::collections::btree_map::Entry::Occupied(entry) => entry.into_mut(),
                std::collections::btree_map::Entry::Vacant(entry) => {
                    let (tx, rx) = mpsc::channel::<Work>();
                    if let Err(error) = std::thread::Builder::new().spawn(move || {
                        while let Ok(work) = rx.recv() {
                            work();
                        }
                    }) {
                        let _ = sender.send((
                            key,
                            Err(crate::KernelError::runtime(format!(
                                "Cannot start model worker: {error}"
                            ))),
                        ));
                        continue;
                    }
                    entry.insert(tx)
                }
            };
            let failed = key.clone();
            if worker
                .send(Box::new(move || {
                    let key_notice = key.clone();
                    let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                        model.run_linked(
                            &body,
                            Some(Arc::new(move |notice| {
                                let mut data = notice.as_object().cloned().unwrap_or_default();
                                let kind = data
                                    .remove("kind")
                                    .and_then(|v| v.as_str().map(str::to_owned))
                                    .unwrap_or("capability.notice".into());
                                let mut event = KernelEvent::new(kind, data);
                                event.request_id = notice_request.clone();
                                event.turn_id = key_notice.clone();
                                event.task_id = key_notice.clone();
                                event.pid = Some(pid);
                                sink.emit(event);
                            })),
                            &request_id,
                        )
                    }))
                    .unwrap_or_else(|_| Err(crate::KernelError::runtime("Model worker failed")));
                    let _ = sender.send((key, result));
                }))
                .is_err()
            {
                self.workers.remove(&core);
                let _ = self.sender.send((
                    failed,
                    Err(crate::KernelError::runtime("Model worker disconnected")),
                ));
            }
        }
    }
}
