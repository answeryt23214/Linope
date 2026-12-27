use super::resource_record::ProcessResourceRecord;
use crate::{
    Result,
    resource::memory::backends::{read_json, replace_json},
};
use serde_json::json;
use std::path::Path;
pub fn read(path: &Path) -> Result<Vec<ProcessResourceRecord>> {
    let body = read_json(path)?;
    let mut records = Vec::new();
    for row in body["records"].as_array().into_iter().flatten() {
        let mut row = row.clone();
        if let Some(obj) = row.as_object_mut() {
            obj.remove("process_id");
        }
        if row["pid"].as_i64().unwrap_or(0) <= 0 {
            continue;
        }
        records.push(serde_json::from_value(row)?);
    }
    Ok(records)
}
pub fn write(path: &Path, records: &[ProcessResourceRecord]) -> Result<()> {
    replace_json(path, &json!({"records":records}))
}
