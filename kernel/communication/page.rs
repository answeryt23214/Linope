use crate::hypermedia::{
    handle::opaque, link::Link, memory_page::memory_page, representation::Representation,
};
use serde_json::{Value, json};
use std::collections::BTreeMap;
#[derive(Debug, Clone)]
pub struct CommandOffer {
    pub way: String,
    pub capability: String,
    pub pid: i64,
    pub schema: Value,
}
impl CommandOffer {
    pub fn relation(&self) -> String {
        format!("{}:{}", self.way, self.capability)
    }
    pub fn pointer(&self) -> String {
        match self.way.as_str() {
            "start" => format!("process start {}", self.capability),
            "ask" => format!("ask {} -- ", self.pid),
            _ => format!("load tool {} -- ", self.pid),
        }
    }
}
pub fn catalog_offers(
    names: &[String],
    catalog: &Value,
    running: &BTreeMap<String, i64>,
) -> Vec<CommandOffer> {
    let mut offers = Vec::new();
    for name in names {
        let schemas: Vec<_> = catalog[name]["schemas"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|v| v.is_object())
            .collect();
        if schemas.is_empty() {
            continue;
        }
        let pid = running.get(name).copied().unwrap_or(0);
        if pid <= 0 {
            offers.push(CommandOffer {
                way: "start".into(),
                capability: name.clone(),
                pid: 0,
                schema: schemas[0]["parameters"].clone(),
            });
        } else {
            for schema in schemas {
                offers.push(CommandOffer {
                    way: "tool".into(),
                    capability: name.clone(),
                    pid,
                    schema: schema["parameters"].clone(),
                });
            }
        }
    }
    offers
}
pub fn looks_like_command(line: &str) -> bool {
    line == "answer"
        || ["process start ", "load tool ", "ask ", "show "]
            .iter()
            .any(|prefix| line.starts_with(prefix))
}
pub fn pointer_payload(text: &str) -> Option<Value> {
    let value: Value = serde_json::from_str(text).ok()?;
    value
        .is_object()
        .then_some(value)
        .filter(|v| v.get("pointer").is_some())
}
pub fn read_model_reply(text: &str, offers: &[CommandOffer]) -> (String, Value) {
    let allowed: Vec<_> = offers.iter().map(CommandOffer::pointer).collect();
    let matches = |line: &str| {
        allowed.iter().any(|pointer| {
            line == pointer || (pointer.ends_with(" -- ") && line.starts_with(pointer))
        })
    };
    let reject = |got: &str| {
        (
            "reject".into(),
            json!({"error":"This reply does not match a link on the page","got":got,"allowed":allowed}),
        )
    };
    let stripped = text.trim();
    if let Some(pointer) = pointer_payload(stripped) {
        let mut line = pointer["pointer"].as_str().unwrap_or("").trim().to_owned();
        if line == "answer" {
            return (
                "answer".into(),
                json!(
                    pointer["body"]
                        .as_str()
                        .map(str::to_owned)
                        .unwrap_or_else(|| if pointer["body"].is_null() {
                            String::new()
                        } else {
                            crate::scheduler::access::python_spaced_json(&pointer["body"])
                        })
                ),
            );
        }
        if line.ends_with("-- ") {
            line.push_str(pointer["body"].as_str().unwrap_or(""));
        }
        return if matches(&line) {
            ("commands".into(), json!([line]))
        } else {
            reject(&line)
        };
    }
    let commands: Vec<_> = text
        .lines()
        .map(str::trim)
        .filter(|line| looks_like_command(line))
        .collect();
    if commands == ["answer"] {
        return (
            "answer".into(),
            json!(
                text.lines()
                    .filter(|l| l.trim() != "answer")
                    .collect::<Vec<_>>()
                    .join("\n")
                    .trim()
            ),
        );
    }
    if !commands.is_empty() {
        if commands
            .iter()
            .all(|line| *line != "answer" && matches(line))
        {
            ("commands".into(), json!(commands))
        } else {
            reject(stripped)
        }
    } else {
        ("answer".into(), json!(stripped))
    }
}
pub fn model_page(
    rows: &[Value],
    scope: &str,
    seq: u64,
    commands: &[CommandOffer],
    read: Option<&[Value]>,
    state: Option<&str>,
) -> Representation {
    let mut page = memory_page(rows, seq, read, state);
    let mut details = crate::Object::new();
    for offer in commands {
        let rel = offer.relation();
        let pointer = offer.pointer();
        page.links.push(Link::new(
            &rel,
            &pointer,
            &opaque(&[scope, &seq.to_string(), &pointer]),
        ));
        let mut detail = json!({"capability":offer.capability});
        if offer.pid != 0 {
            detail["pid"] = json!(offer.pid);
        }
        if offer.schema.is_object() {
            detail["schema"] = offer.schema.clone();
        }
        details.insert(rel, detail);
    }
    if !scope.is_empty() {
        page.links.push(Link::new(
            "memory",
            scope,
            &opaque(&[scope, &seq.to_string(), "memory"]),
        ));
        details.insert("memory".into(), json!({"scope":scope}));
    }
    page.links.push(Link::new(
        "answer",
        "answer",
        &opaque(&[scope, &seq.to_string(), "answer"]),
    ));
    page.facts.insert("details".into(), Value::Object(details));
    page
}
