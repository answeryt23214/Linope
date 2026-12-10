use crate::Result;
use serde_json::{Value, json};
use std::path::Path;
pub fn host_isolator(root: &Path, argv: &[String], cwd: &str, policy: &Value) -> Result<Value> {
    if policy["mode"] == "danger-full-access" {
        return Ok(
            json!({"argv":argv,"cwd":cwd,"enforcement":null,"denial_signatures":[],"runner_failure_rules":[]}),
        );
    }
    super::sandbox_vocab::gate(
        root,
        &json!({"op":"confine","argv":argv,"mode":policy["mode"],"workspace_root":policy["cwd"],"scope":policy["scope"],"roots":policy["roots"],"writable_roots":policy["writable_roots"]}),
    )
}
pub fn runner_failure_detail(code: i32, stderr: &str, rules: &[Value]) -> Option<String> {
    if code == 0 {
        return None;
    }
    for rule in rules {
        let allowed = rule
            .get("allowed_exit_codes")
            .or_else(|| rule.get("allowedExitCodes"))
            .and_then(Value::as_array);
        if allowed
            .is_some_and(|xs| !xs.is_empty() && !xs.iter().any(|v| v.as_i64() == Some(code as i64)))
        {
            continue;
        }
        let info = rule
            .get("informational_lines")
            .or_else(|| rule.get("informationalLines"))
            .and_then(Value::as_array);
        let signatures = rule
            .get("fatal_signatures")
            .or_else(|| rule.get("fatalSignatures"))
            .and_then(Value::as_array);
        for raw in stderr.lines() {
            let text = raw.trim().to_lowercase();
            if info.is_some_and(|xs| {
                xs.iter()
                    .filter_map(Value::as_str)
                    .any(|v| v.trim().to_lowercase() == text)
            }) {
                continue;
            }
            if signatures.is_some_and(|xs| {
                xs.iter()
                    .filter_map(Value::as_str)
                    .any(|s| !s.is_empty() && text.contains(&s.to_lowercase()))
            }) {
                return Some(raw.trim().into());
            }
        }
    }
    None
}
pub fn denial_in_output(code: i32, stderr: &str, signatures: &[String]) -> bool {
    code != 0
        && signatures
            .iter()
            .any(|s| stderr.to_lowercase().contains(&s.to_lowercase()))
}
