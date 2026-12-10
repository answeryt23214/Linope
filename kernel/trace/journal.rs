use crate::{KernelError, Object, Result};
use serde_json::Value;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

pub fn journal_path(folder: &Path) -> PathBuf {
    folder.join(".linope/log/session.jsonl")
}
pub fn journal_beside(ledger: &Path) -> PathBuf {
    ledger
        .parent()
        .unwrap_or(Path::new("."))
        .join("log/session.jsonl")
}
#[derive(Debug, Clone)]
pub struct Journal {
    pub path: PathBuf,
}
impl Journal {
    pub fn new(path: impl Into<PathBuf>) -> Self {
        Self { path: path.into() }
    }
    pub fn append(&self, event: Object) -> Result<()> {
        if let Some(parent) = self.path.parent() {
            fs::create_dir_all(parent)?;
        }
        let mut line = Object::new();
        line.insert(
            "time".into(),
            Value::String(crate::resource::memory::runtime::now()),
        );
        line.extend(event);
        let mut file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.path)?;
        writeln!(file, "{}", serde_json::to_string(&line)?)?;
        Ok(())
    }
    pub fn rows(&self) -> Result<Vec<Object>> {
        if !self.path.is_file() {
            return Ok(Vec::new());
        }
        fs::read_to_string(&self.path)?
            .lines()
            .filter(|line| !line.trim().is_empty())
            .map(|line| {
                serde_json::from_str::<Value>(line)?
                    .as_object()
                    .cloned()
                    .ok_or_else(|| KernelError::value("journal row is not an object"))
            })
            .collect()
    }
}
