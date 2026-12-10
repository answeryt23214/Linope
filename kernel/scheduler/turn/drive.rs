use crate::{
    Result,
    command::events::{EventSink, KernelEvent},
    scheduler::model_core::{book::Book, cores::Cores},
    thread::ThreadTable,
};
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    sync::{
        Arc, Mutex,
        mpsc::{self, Receiver, Sender},
    },
};
pub struct Turn {
    pub key: String,
    pub pid: i64,
    pub body: Value,
    pub line: String,
    pub request_id: String,
    pub core: Option<usize>,
    pub table: Arc<Mutex<ThreadTable>>,
}
pub struct Completion {
    pub pid: i64,
    pub line: String,
    pub result: Result<Value>,
}
pub struct Drive {
    pub book: Book,
    pub cores: Arc<Cores>,
    pub turns: BTreeMap<String, Turn>,
    sender: Sender<(String, Result<Value>)>,
    mailbox: Receiver<(String, Result<Value>)>,
    sink: Arc<dyn EventSink>,
    announced: Vec<usize>,
}
impl Drive {
    pub fn new(cores: Arc<Cores>, sink: Arc<dyn EventSink>) -> Self {
        let (sender, mailbox) = mpsc::channel();
        Self {
            book: Book::default(),
            cores,
            turns: BTreeMap::new(),
            sender,
            mailbox,
            sink,
            announced: Vec::new(),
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
        self.turns.insert(
            key.clone(),
            Turn {
                key: key.clone(),
                pid,
                table,
                body,
                line: line.into(),
                request_id: request_id.into(),
                core: None,
            },
        );
        key
    }
    pub fn step(&mut self) -> Vec<Completion> {
        let mut completed = Vec::new();
        while let Ok((key, result)) = self.mailbox.try_recv() {
            if let Some(turn) = self.turns.remove(&key) {
                let value = match &result {
                    Ok(value) => json!(
                        value
                            .as_str()
                            .map(str::to_owned)
                            .unwrap_or_else(|| crate::scheduler::access::python_spaced_json(value))
                    ),
                    Err(error) => json!(error.message),
                };
                let mut registers = crate::Object::new();
                if let Err(error) = &result {
                    registers.insert("error".into(), json!(error.message));
                }
                if let Some(task) = turn.table.lock().unwrap().get_mut(&key) {
                    task.land(value, "done", registers);
                }
                self.book.finish(&key);
                completed.push(Completion {
                    pid: turn.pid,
                    line: turn.line,
                    result,
                });
            }
        }
        while let Some(core) = self.cores.free_ids(&self.book).first().copied() {
            let Some(key) = self.book.peek_ready().map(str::to_owned) else {
                break;
            };
            let Some(turn) = self.turns.get_mut(&key) else {
                self.book.finish(&key);
                continue;
            };
            if self.book.grant(core, Some(&key)).is_none() {
                break;
            }
            turn.core = Some(core);
            if let Some(task) = turn.table.lock().unwrap().get_mut(&key) {
                task.move_to("using_model", Default::default());
            }
            let (model, body, sender, sink, request_id, pid) = (
                self.cores.model_for(core).unwrap(),
                turn.body.clone(),
                self.sender.clone(),
                self.sink.clone(),
                turn.request_id.clone(),
                turn.pid,
            );
            std::thread::spawn(move || {
                let key_notice = key.clone();
                let result = model.run(
                    &body,
                    Some(Arc::new(move |notice| {
                        let mut data = notice.as_object().cloned().unwrap_or_default();
                        let kind = data
                            .remove("kind")
                            .and_then(|v| v.as_str().map(str::to_owned))
                            .unwrap_or("capability.notice".into());
                        let mut event = KernelEvent::new(kind, data);
                        event.request_id = request_id.clone();
                        event.turn_id = key_notice.clone();
                        event.pid = Some(pid);
                        sink.emit(event);
                    })),
                );
                let _ = sender.send((key, result));
            });
        }
        let mut busy = self.book.using_cores();
        busy.sort();
        if busy != self.announced {
            self.announced = busy.clone();
            let mut event=KernelEvent::new("model.slot",json!({"busy":!busy.is_empty(),"core":if busy.len()==1{Some(busy[0])}else{None},"busy_cores":busy,"count":self.cores.count(),"cores":self.cores.count()}).as_object().unwrap().clone());
            event.seq = 0;
            self.sink.emit(event);
        }
        completed
    }
}
