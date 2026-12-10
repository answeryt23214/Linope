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
    let mut links = vec![Link::new("self", &pid, &pid)];
    if state == "with" && !counterpart.is_empty() {
        links.push(Link::new("with", counterpart, counterpart));
    }
    if state == "sleeping" {
        links.push(Link::new(
            "stop",
            &pid,
            &opaque(&["stop", &pid, &record.started]),
        ));
    }
    for peer in shares {
        if !peer.is_empty() && peer != &pid {
            links.push(Link::new("share", peer, peer));
        }
    }
    let memory = record.leases.iter().find(|r| r.kind == "memory");
    if let Some(scope) = memory
        .and_then(|r| r.identity.get("scope"))
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
    {
        links.push(Link::new("memory", scope, scope));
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
pub fn page_document(page: &Representation) -> Value {
    json!({"facts":page.facts,"links":page.links.iter().map(|link|json!({"rel":link.relation,"resource":link.resource_id})).collect::<Vec<_>>()})
}
