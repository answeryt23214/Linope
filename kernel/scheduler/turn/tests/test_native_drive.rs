use crate::{
    Result,
    command::events::CollectingEventSink,
    scheduler::{
        model_core::{
            cores::Cores,
            model::{ModelCard, ModelDriver, Notice},
        },
        turn::drive::Drive,
    },
    thread::ThreadTable,
};
use serde_json::{Value, json};
use std::sync::{Arc, Condvar, Mutex};
#[derive(Default)]
struct Driver {
    active: Mutex<Vec<String>>,
    gate: (Mutex<Vec<String>>, Condvar),
}
impl ModelDriver for Driver {
    fn resolve_card(&self, capability: &str, _: &[(String, String)], _: &str) -> Result<ModelCard> {
        Ok(ModelCard {
            capability: capability.into(),
            card_id: "test".into(),
            provider: "test".into(),
            model: "test".into(),
            context_limit: 4096,
            call_params: Default::default(),
            api_key_env: String::new(),
            env_file: String::new(),
        })
    }
    fn run(&self, _: &ModelCard, body: &Value, on_notice: Option<Notice>) -> Result<Value> {
        let key = body.as_str().unwrap().to_owned();
        self.active.lock().unwrap().push(key.clone());
        if let Some(notice) = on_notice {
            notice(json!({"kind":"model.delta","text":key}));
        }
        let mut released = self.gate.0.lock().unwrap();
        while !released.contains(&key) {
            released = self.gate.1.wait(released).unwrap();
        }
        Ok(json!(format!("answer:{key}")))
    }
}
impl Driver {
    fn release(&self, key: &str) {
        self.gate.0.lock().unwrap().push(key.into());
        self.gate.1.notify_all();
    }
}
fn until(mut predicate: impl FnMut() -> bool) {
    let start = std::time::Instant::now();
    while !predicate() {
        assert!(start.elapsed().as_secs() < 5);
        std::thread::sleep(std::time::Duration::from_millis(2));
    }
}
#[test]
fn two_cores_run_together_and_a_waiting_task_takes_the_first_released_core() {
    let driver = Arc::new(Driver::default());
    let cores = Arc::new(Cores::new(2, driver.clone()).unwrap());
    cores.use_card("model.test", &[], "").unwrap();
    let sink = Arc::new(CollectingEventSink::default());
    let mut drive = Drive::new(cores, sink.clone());
    let table = Arc::new(Mutex::new(ThreadTable::new(7)));
    let a = drive.admit(7, table.clone(), json!("one"), "first", "request-a");
    let b = drive.admit(7, table.clone(), json!("two"), "second", "request-b");
    let c = drive.admit(7, table.clone(), json!("three"), "third", "request-c");
    assert_ne!(a, b);
    assert_ne!(b, c);
    drive.step();
    until(|| driver.active.lock().unwrap().len() == 2);
    assert_eq!(drive.book.using_cores().len(), 2);
    assert!(drive.busy());
    driver.release("two");
    until(|| {
        drive.step();
        driver.active.lock().unwrap().len() == 3
    });
    assert_eq!(
        table.lock().unwrap().get(&b).unwrap().program_counter,
        "done"
    );
    assert_ne!(
        table.lock().unwrap().get(&a).unwrap().program_counter,
        "done"
    );
    driver.release("one");
    driver.release("three");
    until(|| {
        drive.step();
        !drive.busy()
    });
    assert_eq!(
        table.lock().unwrap().get(&a).unwrap().registers["result"],
        "answer:one"
    );
    assert!(
        sink.events()
            .iter()
            .any(|event| event.request_id == "request-c" && event.turn_id == c)
    );
}
