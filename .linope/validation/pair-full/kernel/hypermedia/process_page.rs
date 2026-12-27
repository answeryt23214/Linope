use super::{handle::opaque, link::Link, representation::Representation};
use crate::process::resource_record::{ProcessResourceRecord, RecordStatus};
use serde_json::{Value, json};
pub fn process_page(
    record: &ProcessResourceRecord,
    activity: &str,
    counterpart: &str,
    way: &str,
    shares: &[String],
) -> Representation {
    let state = if record.status == RecordStatus::Closed {
        "closed"
    } else if activity.is_empty() {
        "sleeping"
    } else {
        activity
    };
    let pid = record.pid.to_string();
    let mut links = vec![Link::rpc(
        "self",
        &pid,
        &pid,
        "process.show",
        &json!({"pid": record.pid}).to_string(),
        "",
    )];
    if state == "with" && !counterpart.is_empty() {
        links.push(Link::rpc(
            "with",
            counterpart,
            counterpart,
            "process.show",
            &json!({"pid": counterpart}).to_string(),
            "",
        ));
    }
    if state == "sleeping" {
        links.push(Link::rpc(
            "stop",
            &pid,
            &opaque(&["stop", &pid, &record.started]),
            "process.stop",
            &json!({"instance_id": record.instance_id, "started": record.started, "pid": record.pid}).to_string(),
            "",
        ));
    }
    for peer in shares {
        if !peer.is_empty() && peer != &pid {
            links.push(Link::rpc(
                "share",
                peer,
                peer,
                "process.show",
                &json!({"pid": peer}).to_string(),
                "",
            ));
        }
    }
    let memory = record.leases.iter().find(|r| r.kind == "memory");
    if let Some(scope) = memory
        .and_then(|r| r.identity.get("scope"))
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
    {
        links.push(Link::rpc(
            "memory",
            scope,
            scope,
            "context.read",
            &json!({"selector": scope}).to_string(),
            "",
        ));
    }
    let mut facts = json!({"activity":state,"capability_id":record.capability_id,"pid":record.pid});
    if let Some(memory) = memory {
        facts["memory_id"] = json!(memory.resource_id);
    }
    if state == "with" {
        facts["way"] = json!(way);
    }
    Representation {
        facts: facts.as_object().unwrap().clone(),
        links,
    }
}
