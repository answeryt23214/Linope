use crate::{
    Result,
    trace::journal::{Journal, journal_path},
};
use serde_json::json;
use std::path::Path;
pub fn effective_mode(folder: &Path) -> Result<String> {
    Ok(Journal::new(journal_path(folder))
        .rows()?
        .iter()
        .rev()
        .find(|row| row.get("kind").and_then(|v| v.as_str()) == Some("sandbox/mode"))
        .and_then(|row| row.get("mode").and_then(|v| v.as_str()))
        .unwrap_or("workspace-write")
        .into())
}
pub fn remember_mode(folder: &Path, mode: &str) -> Result<()> {
    super::sandbox_vocab::check_mode(mode)?;
    Journal::new(journal_path(folder)).append(
        json!({"kind":"sandbox/mode","mode":mode})
            .as_object()
            .unwrap()
            .clone(),
    )
}
