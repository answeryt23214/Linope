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
    pub fn method(&self) -> String {
        match self.way.as_str() {
            "start" => "process.launch".into(),
            "ask" => "kernel.ask".into(),
            _ => "resource.operate".into(),
        }
    }
    pub fn rpc_params(&self) -> Value {
        match self.way.as_str() {
            "start" => json!({"capability": self.capability}),
            "ask" => json!({"pid": self.pid}),
            _ => json!({"capability": self.capability, "pid": self.pid}),
        }
    }
    pub fn pointer(&self) -> String {
        self.capability.clone()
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
        let method = offer.method();
        let params = offer.rpc_params();
        page.links.push(Link::rpc(
            &rel,
            &offer.capability,
            &opaque(&[scope, &seq.to_string(), &method, &offer.capability]),
            &method,
            &params.to_string(),
            "",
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
