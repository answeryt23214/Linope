//! File model driver. The logical core number stays separate from the process identity.
use super::model::{ModelCard, ModelDriver, Notice};
use crate::file_system::mailbox;
use crate::{KernelError, Result};
use serde_json::Value;
use std::{
    path::PathBuf,
    sync::{Arc, Mutex},
    time::Duration,
};

type ModelCall = dyn Fn(&str, &Value) -> Result<Value> + Send + Sync;
pub struct IpcModelDriver {
    call: Mutex<Option<Arc<ModelCall>>>,
    files: Mutex<Option<(PathBuf, String)>>,
}
impl IpcModelDriver {
    pub fn disconnected() -> Self {
        Self {
            call: Mutex::new(None),
            files: Mutex::new(None),
        }
    }
    pub fn connect_mailbox(&self, root: PathBuf, epoch: impl Into<String>) {
        *self.files.lock().expect("model files poisoned") = Some((root, epoch.into()));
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
        // Release the mapping lock before blocking: other cores use this driver too.
        let files = self.files.lock().expect("model files poisoned").clone();
        if let Some((root, epoch)) = files {
            let params = serde_json::json!({
                "card": card.card_id,
                "options":card.call_params,
                "request_id": request_id,
                "body": body,
                "transport": "file_system",
            });
            mailbox::post_model_call(&root, &epoch, &request_id, &params)?;
            return mailbox::wait_model_result(
                &root,
                &epoch,
                &request_id,
                // The runtime owns deadlines. Only a provider reply or exit
                // acknowledges termination and makes this core reusable.
                Duration::MAX,
            );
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
                "transport": "file_system",
            }),
        )
    }
    fn cancel(&self, request_id: &str) {
        if let Some(call) = self.call.lock().expect("model driver poisoned").as_ref() {
            let _ = call("cancel", &serde_json::json!({"request_id": request_id}));
        }
    }
}
