//! Each model worker submits one in-memory call and waits for its own reply.
use super::model::{ModelCard, ModelDriver, Notice};
use crate::{KernelError, Result};
use serde_json::Value;
use std::sync::{Arc, Mutex, mpsc};
pub(crate) struct Request {
    pub id: String,
    pub params: Value,
    pub reply: mpsc::Sender<Result<Value>>,
}

type ModelCall = dyn Fn(&str, &Value) -> Result<Value> + Send + Sync;
pub struct IpcModelDriver {
    call: Mutex<Option<Arc<ModelCall>>>,
    requests: Option<mpsc::Sender<Request>>,
}
impl IpcModelDriver {
    pub fn disconnected() -> Self {
        Self {
            call: Mutex::new(None),
            requests: None,
        }
    }
    pub(crate) fn linked() -> (Self, mpsc::Receiver<Request>) {
        let (send, receive) = mpsc::channel();
        (
            Self {
                requests: Some(send),
                ..Self::disconnected()
            },
            receive,
        )
    }
    pub fn connect(&self, call: Arc<ModelCall>) {
        *self.call.lock().expect("model driver poisoned") = Some(call);
    }
}
impl ModelDriver for IpcModelDriver {
    fn resolve_card(
        &self,
        capability: &str,
        changes: &[(String, String)],
        env_file: &str,
    ) -> Result<ModelCard> {
        let guard = self.call.lock().expect("model driver poisoned");
        let Some(call) = guard.as_ref() else {
            return Err(KernelError::new("CapabilityNotConnected", "能力未连接"));
        };
        let value = call(
            "resolve",
            &serde_json::json!({"capability": capability,"changes":changes,"env_file":env_file}),
        )?;
        serde_json::from_value(value).map_err(|error| KernelError::value(error.to_string()))
    }
    fn run(&self, card: &ModelCard, body: &Value, _on_notice: Option<Notice>) -> Result<Value> {
        self.run_linked(card, body, None, "")
    }
    fn run_linked(
        &self,
        card: &ModelCard,
        body: &Value,
        _on_notice: Option<Notice>,
        request_id: &str,
    ) -> Result<Value> {
        let request_id = if request_id.is_empty() {
            format!("req_{}", crate::resource::lease::random_hex(8))
        } else {
            request_id.to_string()
        };
        if let Some(queue) = &self.requests {
            let (reply, receiver) = mpsc::channel();
            let stopped = |_| KernelError::runtime("Model runtime stopped");
            queue
                .send(Request {
                    id: request_id,
                    params: serde_json::json!({"options":card.call_params,"body":body}),
                    reply,
                })
                .map_err(stopped)?;
            // Only provider completion or exit releases a running core.
            return receiver
                .recv()
                .map_err(|_| KernelError::runtime("Model request ended"))?;
        }
        let guard = self.call.lock().expect("model driver poisoned");
        let Some(call) = guard.as_ref() else {
            return Err(KernelError::new("CapabilityNotConnected", "能力未连接"));
        };
        call(
            "run",
            &serde_json::json!({
                "card": card.card_id,
                "request_id": request_id,
                "body": body,
                "options": card.call_params,
            }),
        )
    }
    fn cancel(&self, request_id: &str) {
        if let Some(call) = self.call.lock().expect("model driver poisoned").as_ref() {
            let _ = call("cancel", &serde_json::json!({"request_id": request_id}));
        }
    }
}
