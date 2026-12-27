use crate::{KernelError, Result};
use serde_json::Value;
use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;
#[derive(Clone)]
pub struct Receipt {
    pub request_id: String,
    pub pid: i64,
    inner: Arc<(Mutex<Option<Result<Value>>>, Condvar)>,
}
impl Receipt {
    pub fn new(request_id: String, pid: i64) -> Self {
        Self {
            request_id,
            pid,
            inner: Arc::new((Mutex::new(None), Condvar::new())),
        }
    }
    pub fn ready(&self) -> bool {
        self.inner.0.lock().unwrap().is_some()
    }
    pub fn complete(&self, result: Result<Value>) {
        *self.inner.0.lock().unwrap() = Some(result);
        self.inner.1.notify_all();
    }
    pub fn wait(&self, timeout: Duration) -> Result<Value> {
        let guard = self.inner.0.lock().unwrap();
        let (guard, _) = self
            .inner
            .1
            .wait_timeout_while(guard, timeout, |v| v.is_none())
            .unwrap();
        guard
            .clone()
            .unwrap_or_else(|| Err(KernelError::new("TimeoutError", "request timed out")))
    }
}
