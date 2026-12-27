use crate::Object;
use serde_json::json;
pub fn open_state(identity: &Object) -> Object {
    json!({"scope":identity.get("scope").and_then(|v| v.as_str()).unwrap_or(""), "backend":identity.get("backend").and_then(|v| v.as_str()).unwrap_or("")}).as_object().unwrap().clone()
}
