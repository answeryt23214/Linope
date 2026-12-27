use super::grammar::CommandResult;
use crate::KernelError;
use crate::communication::events::*;
use serde_json::json;

#[test]
fn internal_event_optional_fields_preserve_correlation() {
    let event = KernelEvent::new("task.step", Default::default());
    assert_eq!(
        serde_json::to_value(&event).unwrap(),
        json!({"version":1,"kind":"task.step","seq":0,"data":{}})
    );
    let mut correlated = event;
    correlated.pid = Some(41);
    correlated.request_id = "r1".into();
    correlated.turn_id = "41.t1".into();
    let wire = serde_json::to_value(&correlated).unwrap();
    assert_eq!(wire["pid"], 41);
    assert_eq!(wire["request_id"], "r1");
    assert_eq!(wire["turn_id"], "41.t1");
}

#[test]
fn result_has_exactly_one_value_or_error() {
    assert_eq!(
        CommandResult::default().payload(),
        json!({"ok":true,"value":null})
    );
    let result = CommandResult {
        value: json!("discard"),
        error: Some(KernelError::value("bad")),
    };
    assert_eq!(
        result.payload(),
        json!({"ok":false,"error":{"code":"ValueError","message":"bad","details":{}}})
    );
}
