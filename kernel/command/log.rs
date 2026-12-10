use crate::{
    Result,
    command::{parser::usage, runtime::KernelRuntime},
};
use serde_json::{Value, json};
pub fn run(runtime: &KernelRuntime, args: &[String]) -> Result<Value> {
    if args.len() > 1 {
        return Err(usage("usage: log [pid]"));
    }
    let pid = args
        .first()
        .map(|pid| super::process::listen::parse_pid(pid))
        .transpose()?;
    let journal = crate::trace::journal::Journal::new(crate::trace::journal::journal_beside(
        runtime.book.ledger.as_ref().unwrap(),
    ));
    if !journal.path.is_file() {
        return Err(crate::KernelError::new(
            "FileNotFoundError",
            "No turn log yet",
        ));
    }
    let rows: Vec<_> = journal
        .rows()?
        .into_iter()
        .filter(|row| pid.is_none_or(|pid| row.get("pid").and_then(Value::as_i64) == Some(pid)))
        .collect();
    if rows.is_empty()
        && let Some(pid) = pid
    {
        return Err(crate::KernelError::new(
            "LookupError",
            format!("Turn log has no such pid: {pid}"),
        ));
    }
    Ok(json!(rows))
}
