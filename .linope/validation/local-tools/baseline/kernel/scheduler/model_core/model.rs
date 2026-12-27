//! A model is a compute core. It has no capability pid or resource ledger.
use crate::{KernelError, Object, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::sync::{Arc, Mutex};

pub type Notice = Arc<dyn Fn(Value) + Send + Sync>;
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ModelCard {
    pub capability: String,
    pub card_id: String,
    pub provider: String,
    pub model: String,
    pub context_limit: usize,
    #[serde(default)]
    pub call_params: Object,
    #[serde(default)]
    pub api_key_env: String,
    #[serde(default)]
    pub env_file: String,
}
/// Implemented by the external provider transport, not a Python import.
/// Resolving returns configuration; it never moves the underlying card file.
pub trait ModelDriver: Send + Sync {
    fn resolve_card(
        &self,
        capability: &str,
        changes: &[(String, String)],
        env_file: &str,
    ) -> Result<ModelCard>;
    fn run(&self, card: &ModelCard, body: &Value, on_notice: Option<Notice>) -> Result<Value>;
    fn run_linked(
        &self,
        card: &ModelCard,
        body: &Value,
        on_notice: Option<Notice>,
        request_id: &str,
    ) -> Result<Value> {
        let _ = request_id;
        self.run(card, body, on_notice)
    }
    fn cancel(&self, _request_id: &str) {}
}

/// Native mechanisms can exist before an external capability is connected.
pub struct DisconnectedModelDriver;
impl ModelDriver for DisconnectedModelDriver {
    fn resolve_card(
        &self,
        _capability: &str,
        _changes: &[(String, String)],
        _env_file: &str,
    ) -> Result<ModelCard> {
        Err(KernelError::new("CapabilityNotConnected", "能力未连接"))
    }
    fn run(&self, _card: &ModelCard, _body: &Value, _on_notice: Option<Notice>) -> Result<Value> {
        Err(KernelError::new("CapabilityNotConnected", "能力未连接"))
    }
}
#[derive(Default)]
struct State {
    card: Option<ModelCard>,
    running: bool,
}
pub struct Model {
    state: Mutex<State>,
    driver: Arc<dyn ModelDriver>,
}
impl Model {
    pub fn new(driver: Arc<dyn ModelDriver>) -> Self {
        Self {
            state: Mutex::new(State::default()),
            driver,
        }
    }
    pub fn card(&self) -> Option<ModelCard> {
        self.state
            .lock()
            .expect("model state poisoned")
            .card
            .clone()
    }
    pub fn busy(&self) -> bool {
        self.state.lock().expect("model state poisoned").running
    }
    pub fn context_limit(&self) -> usize {
        self.card().map_or(0, |card| card.context_limit)
    }
    pub fn install_card(&self, card: ModelCard) -> Result<()> {
        let mut state = self.state.lock().expect("model state poisoned");
        if state.running {
            return Err(KernelError::runtime("model_busy"));
        }
        state.card = Some(card);
        Ok(())
    }
    pub fn info(&self) -> Value {
        match self.card() {
            None => json!({"configured":false}),
            Some(card) => {
                json!({"configured":true,"capability":card.capability,"card":card.card_id,"provider":card.provider,"model":card.model,"context_limit":card.context_limit})
            }
        }
    }
    pub fn run(&self, body: &Value, on_notice: Option<Notice>) -> Result<Value> {
        let card = {
            let mut state = self.state.lock().expect("model state poisoned");
            let card = state
                .card
                .clone()
                .ok_or_else(|| KernelError::runtime("model_not_configured"))?;
            if state.running {
                return Err(KernelError::runtime("model_busy"));
            }
            state.running = true;
            card
        };
        let _lease = Running(self);
        self.driver.run(&card, body, on_notice)
    }
    pub fn run_linked(
        &self,
        body: &Value,
        on_notice: Option<Notice>,
        request_id: &str,
    ) -> Result<Value> {
        let card = {
            let mut state = self.state.lock().expect("model state poisoned");
            let card = state
                .card
                .clone()
                .ok_or_else(|| KernelError::runtime("model_not_configured"))?;
            if state.running {
                return Err(KernelError::runtime("model_busy"));
            }
            state.running = true;
            card
        };
        let _lease = Running(self);
        self.driver.run_linked(&card, body, on_notice, request_id)
    }
}
/// Release the logical core after success, error, or unwinding. No inference retry.
struct Running<'a>(&'a Model);
impl Drop for Running<'_> {
    fn drop(&mut self) {
        self.0.state.lock().expect("model state poisoned").running = false;
    }
}
