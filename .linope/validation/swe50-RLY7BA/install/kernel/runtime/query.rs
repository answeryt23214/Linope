use crate::runtime::KernelRuntime;
use crate::{KernelError, Result};
use serde_json::{Value, json};

impl KernelRuntime {
    pub(crate) fn current_instance(&self, pid: i64) -> Result<&str> {
        self.book
            .records
            .get(&pid)
            .filter(|row| {
                !row.historical && row.kernel_epoch == self.epoch && !row.instance_id.is_empty()
            })
            .map(|row| row.instance_id.as_str())
            .ok_or_else(|| {
                KernelError::value(format!("Unknown PID in this workspace epoch: {pid}"))
            })
    }
    pub(crate) fn trace(&self, pid: i64) -> Result<Value> {
        let instance = self.current_instance(pid)?;
        let mut rows = crate::trace::activity::ActivityLog {
            path: self.workspace.join(".linope/activity.jsonl"),
        }
        .for_process(pid)?;
        rows.retain(|row| row.get("instance_id").and_then(Value::as_str) == Some(instance));
        // Current activity events need no second on-disk copy of prompt or turn bodies.
        for event in self
            .sessions
            .events
            .iter()
            .filter(|e| e.pid == Some(pid) && e.instance_id == instance)
        {
            rows.push(json!({"pid":pid,"instance_id":instance,"activity":event.kind,"seq":event.seq,"request_id":event.request_id}).as_object().unwrap().clone());
        }
        Ok(json!(rows))
    }
}
