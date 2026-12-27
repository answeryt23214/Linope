use super::{link::Link, representation::Representation, uri};
use crate::{KernelError, Result};
use serde_json::{Value, json};
pub fn link_payload(link: &Link, base: &str, kind: &str) -> Result<Value> {
    if !["file", "resource"].contains(&kind) {
        return Err(KernelError::value(format!(
            "unsupported resource type: {kind}"
        )));
    }
    let (href, method, mime) = match link.relation.as_str() {
        "self" => (uri::resource_uri(link, base)?, "GET", "application/json"),
        "content" => (
            uri::content_uri(link, base)?,
            "GET",
            "text/plain; charset=utf-8",
        ),
        "pin" | "swap" | "admit" => (uri::action_uri(link, base)?, "POST", "application/json"),
        _ => {
            return Err(KernelError::value(format!(
                "unsupported {kind} relation: {}",
                link.relation
            )));
        }
    };
    Ok(json!({"rel":link.relation,"href":href,"method":method,"type":mime}))
}
pub fn representation_payload(
    page: &Representation,
    base: &str,
    kind: &str,
    id: Option<&str>,
) -> Result<Value> {
    let mut payload = Value::Object(page.facts.clone());
    payload["type"] = json!(kind);
    if let Some(id) = id {
        payload["id"] = json!(id);
    }
    let mut links = crate::Object::new();
    for link in &page.links {
        links.insert(link.relation.clone(), link_payload(link, base, kind)?);
    }
    payload["_links"] = Value::Object(links);
    Ok(payload)
}
pub fn links_for_state(path: &str, handle: &str, state: &str) -> Vec<Link> {
    let relations = match state {
        "swapped" => vec!["self", "admit"],
        "pinned" => vec!["self", "content"],
        _ => vec!["self", "content", "pin", "swap"],
    };
    relations
        .into_iter()
        .map(|rel| Link::new(rel, path, handle))
        .collect()
}
pub fn file_resource_payload(path: &str, handle: &str, state: &str, base: &str) -> Result<Value> {
    representation_payload(
        &Representation {
            facts: json!({"state":state}).as_object().unwrap().clone(),
            links: links_for_state(path, handle, state),
        },
        base,
        "file",
        Some(handle),
    )
}
