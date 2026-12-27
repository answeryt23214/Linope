use crate::{
    Result,
    communication::events::{CollectingEventSink, NullEventSink},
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
use std::{
    sync::{
        Arc, Condvar, Mutex,
        atomic::{AtomicUsize, Ordering},
    },
    thread::ThreadId,
    time::{Duration, Instant},
};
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
    assert!(
        sink.events()
            .iter()
            .any(|event| event.kind == "model.assign")
    );
    assert!(
        sink.events()
            .iter()
            .any(|event| event.kind == "model.release")
    );
}

#[test]
fn failed_admissions_preserve_pending_and_running_calls() {
    let driver = Arc::new(Driver::default());
    let cores = Arc::new(Cores::new(3, driver.clone()).unwrap());
    cores.use_card("model.test", &[], "").unwrap();
    let mut drive = Drive::new(cores, Arc::new(NullEventSink));
    for id in ["one", "two", "three"] {
        drive.enqueue(id, 7, json!(id)).unwrap();
    }
    drive.step_limited(1);
    for id in ["one", "two"] {
        assert!(drive.enqueue(id, 8, json!("replacement")).is_err());
    }
    drive.book.fail_next_reserve = true;
    let error = drive.enqueue("four", 8, Value::Null).unwrap_err();
    assert_eq!(error.code, "MemoryError");
    assert!(!drive.book.known("four"));
    assert_eq!(drive.turns.len(), 3);
    assert_eq!(drive.book.ready_keys(), ["two", "three"]);
    assert!(!drive.withdraw("one"));
    drive.step_limited(2);
    drive.step_limited(2);
    assert_eq!(drive.book.ready_keys(), ["three"]);
    driver.release("two");
    until(|| {
        let completed = drive.step_limited(1);
        let Some(call) = completed.first() else {
            return false;
        };
        assert_eq!(call.pid, 7);
        assert_eq!(call.result.as_ref().unwrap(), "answer:two");
        true
    });
    assert_eq!(drive.book.peek_ready(), Some("three"));
    driver.release("one");
    until(|| {
        let completed = drive.step_limited(0);
        let Some(call) = completed.first() else {
            return false;
        };
        assert_eq!(call.pid, 7);
        assert_eq!(call.result.as_ref().unwrap(), "answer:one");
        true
    });
    assert!(!drive.book.model_busy());
    assert!(drive.withdraw("three"));
    assert!(!drive.busy());
    drive.enqueue("four", 8, json!("four")).unwrap();
    driver.release("four");
    until(|| !drive.step().is_empty());
    assert!(!drive.busy());
}

const LIMIT: usize = 4;
#[derive(Default)]
struct SimulatedModel {
    gate: (Mutex<bool>, Condvar),
    active: AtomicUsize,
    peak: AtomicUsize,
    workers: Mutex<[Option<ThreadId>; LIMIT]>,
    lifetime: Arc<()>,
}
impl ModelDriver for SimulatedModel {
    fn resolve_card(
        &self,
        name: &str,
        changes: &[(String, String)],
        env: &str,
    ) -> Result<ModelCard> {
        Driver::default().resolve_card(name, changes, env)
    }
    fn run(&self, _: &ModelCard, body: &Value, _: Option<Notice>) -> Result<Value> {
        // A thread-local reference disappears on actual worker exit, not just
        // when Drive drops its channel. Rank modulo LIMIT is checked below.
        thread_local! {
            static TOKEN: std::cell::OnceCell<Arc<()>> = const { std::cell::OnceCell::new() };
        }
        TOKEN.with(|token| {
            token.get_or_init(|| self.lifetime.clone());
        });
        let core = body.as_u64().unwrap() as usize % LIMIT;
        let current = std::thread::current().id();
        let previous = self.workers.lock().unwrap()[core].replace(current);
        assert!(previous.is_none_or(|id| id == current));
        let active = self.active.fetch_add(1, Ordering::SeqCst) + 1;
        self.peak.fetch_max(active, Ordering::SeqCst);
        let (lock, cv) = &self.gate;
        let mut open = lock.lock().unwrap();
        while !*open {
            open = cv.wait(open).unwrap();
        }
        self.active.fetch_sub(1, Ordering::SeqCst);
        Ok(body.clone())
    }
}

// Run one size per test process with LINOPE_QUEUE_SAMPLE=1 for isolated
// Windows process high-water marks. Exclude the sampler from queue timing.
fn sample(stage: &str) -> Duration {
    if !cfg!(windows) || std::env::var_os("LINOPE_QUEUE_SAMPLE").is_none() {
        return Duration::ZERO;
    }
    let start = Instant::now();
    let pid = std::process::id();
    let output = std::process::Command::new("powershell.exe")
        .args(["-NoProfile", "-NonInteractive", "-Command"])
        .arg(format!(
            "$p = Get-Process -Id {pid} -ErrorAction Stop; \
             'threads=' + $p.Threads.Count + ' peak_ws_bytes=' + $p.PeakWorkingSet64"
        ))
        .output()
        .unwrap();
    assert!(output.status.success(), "{:?}", output.stderr);
    println!(
        "{stage} pid={pid} {}",
        String::from_utf8_lossy(&output.stdout).trim()
    );
    start.elapsed()
}

fn stress_queue(n: usize) {
    let model = Arc::new(SimulatedModel::default());
    let cores = Arc::new(Cores::new(LIMIT * 2, model.clone()).unwrap());
    cores.use_card("model.test", &[], "").unwrap();
    let mut drive = Drive::new(cores.clone(), Arc::new(NullEventSink));
    sample("before");
    let start = Instant::now();
    for i in 0..n {
        let body = if i % 2 == 0 {
            json!(i / 2)
        } else {
            Value::Null
        };
        drive.enqueue(&i.to_string(), i as i64, body).unwrap();
    }
    assert!(drive.step_limited(0).is_empty());
    assert!(!drive.book.model_busy());
    let queued = start.elapsed();
    // Pin the head while withdrawing half the queue, then reuse those ids
    // with new payloads at the tail. Stale dispatch would run a null body.
    for i in (1..n).step_by(2).rev() {
        assert!(drive.withdraw(&i.to_string()));
        assert!(!drive.withdraw(&i.to_string()));
    }
    let cancelled = start.elapsed() - queued;
    for i in (1..n).step_by(2) {
        drive
            .enqueue(&i.to_string(), i as i64, json!(n / 2 + i / 2))
            .unwrap();
    }
    let id_at = |rank: usize| (rank * 2) % n + usize::from(rank >= n / 2);
    let mut sampling = Duration::ZERO;
    for first in (0..n).step_by(LIMIT) {
        assert!(drive.step_limited(LIMIT).is_empty());
        for core in 0..LIMIT {
            let id = id_at(first + core).to_string();
            assert_eq!(drive.book.core_for(&id), Some(core));
        }
        if first == 0 {
            until(|| model.active.load(Ordering::SeqCst) == LIMIT);
            drive.step_limited(LIMIT);
            drive.step_limited(1);
            assert_eq!(drive.book.using_cores().len(), LIMIT);
            sampling = sample("saturated");
            *model.gate.0.lock().unwrap() = true;
            model.gate.1.notify_all();
        }
        // Completion order is unconstrained; dispatch order above is FIFO.
        let mut seen = [false; LIMIT];
        while drive.book.model_busy() {
            assert!(start.elapsed() - sampling < Duration::from_secs(60));
            for call in drive.step_limited(0) {
                let rank = call.result.unwrap().as_u64().unwrap() as usize;
                assert_eq!(call.pid, id_at(rank) as i64);
                assert_eq!(call.request_id, call.pid.to_string());
                assert!(!std::mem::replace(&mut seen[rank - first], true));
            }
            std::thread::yield_now();
        }
        assert!(seen.iter().all(|done| *done));
    }
    assert!(!drive.busy() && !cores.busy() && drive.book.peek_ready().is_none());
    until(|| Arc::strong_count(&model.lifetime) == 1);
    let elapsed = start.elapsed() - sampling;
    let workers = model
        .workers
        .lock()
        .unwrap()
        .iter()
        .flatten()
        .copied()
        .collect::<std::collections::HashSet<_>>()
        .len();
    assert_eq!(workers, LIMIT);
    let peak = model.peak.load(Ordering::SeqCst);
    assert_eq!(peak, LIMIT);
    sample("released");
    println!(
        "queued={n} cancelled={} requeued={} completed={n} peak={peak} workers={workers}->0 enqueue={queued:?} cancel={cancelled:?} total={elapsed:?}",
        n / 2,
        n / 2
    );
}

#[test]
fn queue_100_calls() {
    stress_queue(100);
}
#[test]
fn queue_1000_calls() {
    stress_queue(1000);
}
#[test]
fn queue_10000_calls() {
    stress_queue(10000);
}
