use super::{
    cores::Cores,
    model::{ModelCard, ModelDriver, Notice},
};
use crate::{KernelError, Result};
use serde_json::{Value, json};
use std::sync::{
    Arc, Barrier,
    atomic::{AtomicUsize, Ordering},
};

#[derive(Default)]
struct Driver {
    resolves: AtomicUsize,
}
impl ModelDriver for Driver {
    fn resolve_card(
        &self,
        capability: &str,
        changes: &[(String, String)],
        env_file: &str,
    ) -> Result<ModelCard> {
        self.resolves.fetch_add(1, Ordering::SeqCst);
        Ok(ModelCard {
            capability: capability.into(),
            card_id: "test".into(),
            provider: "fake".into(),
            model: changes
                .iter()
                .find(|(name, _)| name == "model")
                .map_or("default", |(_, value)| value)
                .into(),
            context_limit: 1024,
            call_params: Default::default(),
            api_key_env: "API_KEY".into(),
            env_file: env_file.into(),
        })
    }
    fn run(&self, _: &ModelCard, body: &Value, on_notice: Option<Notice>) -> Result<Value> {
        if let Some(notice) = on_notice {
            notice(json!({"kind":"model.delta","text":"hello"}));
        }
        if body == "fail" {
            return Err(KernelError::runtime("provider_failed"));
        }
        Ok(body.clone())
    }
}
#[test]
fn resizing_and_repeated_use_keep_effective_configuration() {
    let driver = Arc::new(Driver::default());
    let cores = Cores::new(1, driver.clone()).unwrap();
    assert!(cores.use_card("tools.read", &[], "").is_err());
    cores
        .use_card(
            "model.test",
            &[("model".into(), "changed".into())],
            "first.env",
        )
        .unwrap();
    cores.set_count(3).unwrap();
    assert!(
        cores
            .models()
            .iter()
            .all(|model| model.card().unwrap().model == "changed")
    );
    cores.use_card("model.test", &[], "second.env").unwrap();
    assert_eq!(driver.resolves.load(Ordering::SeqCst), 1);
    assert!(
        cores
            .models()
            .iter()
            .all(|model| model.card().unwrap().env_file == "second.env")
    );
    assert!(cores.set_count(0).is_err());
    assert_eq!(cores.set_count(1).unwrap()["cores"], 1);
}
#[test]
fn error_releases_the_core_without_retrying() {
    let cores = Cores::new(1, Arc::new(Driver::default())).unwrap();
    assert_eq!(
        cores.run(&json!("hello"), None).unwrap_err().message,
        "model_not_configured"
    );
    cores.use_card("model.test", &[], "").unwrap();
    assert_eq!(
        cores.run(&json!("fail"), None).unwrap_err().message,
        "provider_failed"
    );
    assert!(!cores.busy());
    assert_eq!(cores.run(&json!("ok"), None).unwrap(), "ok");
}
struct Blocking {
    entered: Arc<Barrier>,
    leave: Arc<Barrier>,
}

struct Parallel {
    entered: std::sync::mpsc::Sender<()>,
    release: Arc<Barrier>,
}
impl ModelDriver for Parallel {
    fn resolve_card(
        &self,
        name: &str,
        changes: &[(String, String)],
        env: &str,
    ) -> Result<ModelCard> {
        Driver::default().resolve_card(name, changes, env)
    }
    fn run(&self, _: &ModelCard, body: &Value, _: Option<Notice>) -> Result<Value> {
        self.entered.send(()).unwrap();
        self.release.wait();
        Ok(body.clone())
    }
}

#[test]
fn two_cores_execute_independently_and_a_third_call_reports_busy() {
    let (entered, arrivals) = std::sync::mpsc::channel();
    let release = Arc::new(Barrier::new(3));
    let cores = Arc::new(
        Cores::new(
            2,
            Arc::new(Parallel {
                entered,
                release: release.clone(),
            }),
        )
        .unwrap(),
    );
    cores.use_card("model.test", &[], "").unwrap();
    let first = {
        let cores = cores.clone();
        std::thread::spawn(move || cores.run(&json!("one"), None))
    };
    arrivals
        .recv_timeout(std::time::Duration::from_secs(5))
        .unwrap();
    let second = {
        let cores = cores.clone();
        std::thread::spawn(move || cores.run(&json!("two"), None))
    };
    arrivals
        .recv_timeout(std::time::Duration::from_secs(5))
        .unwrap();
    assert!(cores.models().iter().all(|model| model.busy()));
    assert_eq!(
        cores.run(&json!("three"), None).unwrap_err().message,
        "model_busy"
    );
    release.wait();
    assert_eq!(first.join().unwrap().unwrap(), "one");
    assert_eq!(second.join().unwrap().unwrap(), "two");
    assert!(!cores.busy());
}
impl ModelDriver for Blocking {
    fn resolve_card(
        &self,
        name: &str,
        changes: &[(String, String)],
        env: &str,
    ) -> Result<ModelCard> {
        Driver::default().resolve_card(name, changes, env)
    }
    fn run(&self, _: &ModelCard, body: &Value, _: Option<Notice>) -> Result<Value> {
        self.entered.wait();
        self.leave.wait();
        Ok(body.clone())
    }
}
#[test]
fn busy_calls_cannot_be_preempted_or_reconfigured() {
    let entered = Arc::new(Barrier::new(2));
    let leave = Arc::new(Barrier::new(2));
    let cores = Arc::new(
        Cores::new(
            1,
            Arc::new(Blocking {
                entered: entered.clone(),
                leave: leave.clone(),
            }),
        )
        .unwrap(),
    );
    cores.use_card("model.test", &[], "").unwrap();
    let worker = {
        let cores = cores.clone();
        std::thread::spawn(move || cores.run(&json!("first"), None))
    };
    entered.wait();
    assert_eq!(
        cores.run(&json!("second"), None).unwrap_err().message,
        "model_busy"
    );
    assert!(cores.set_count(2).is_err());
    assert!(cores.use_card("model.other", &[], "").is_err());
    leave.wait();
    assert_eq!(worker.join().unwrap().unwrap(), "first");
    assert!(!cores.busy());
}
