use super::journal::Journal;
use crate::{Object, Result};
use serde_json::json;
use std::fs;
use std::path::PathBuf;

#[derive(Debug, Clone)]
pub struct ActivityLog {
    pub path: PathBuf,
}
impl ActivityLog {
    pub fn append(&self, pid: i64, activity: &str, counterpart: &str, way: &str) -> Result<()> {
        Journal::new(&self.path).append(
            json!({"pid":pid,"activity":activity,"with":counterpart,"way":way})
                .as_object()
                .unwrap()
                .clone(),
        )
    }
    pub fn for_process(&self, pid: i64) -> Result<Vec<Object>> {
        Ok(Journal::new(&self.path)
            .rows()?
            .into_iter()
            .filter(|row| row.get("pid").and_then(|value| value.as_i64()) == Some(pid))
            .collect())
    }
    pub fn latest(&self, pid: i64) -> Result<Option<Object>> {
        Ok(self.for_process(pid)?.pop())
    }
    pub fn forget(&self, pid: i64) -> Result<()> {
        if !self.path.is_file() {
            return Ok(());
        }
        let mut kept = Vec::new();
        for raw in fs::read_to_string(&self.path)?
            .lines()
            .filter(|line| !line.trim().is_empty())
        {
            let row: serde_json::Value = serde_json::from_str(raw)?;
            if row["pid"].as_i64().unwrap_or(0) != pid {
                kept.push(raw.to_owned());
            }
        }
        let text = if kept.is_empty() {
            String::new()
        } else {
            kept.join("\n") + "\n"
        };
        fs::write(&self.path, text)?;
        Ok(())
    }
}
