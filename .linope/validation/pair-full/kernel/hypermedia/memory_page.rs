use super::representation::Representation;
use serde_json::{Value, json};
pub fn memory_page(
    rows: &[Value],
    seq: u64,
    read: Option<&[Value]>,
    state: Option<&str>,
) -> Representation {
    let shown:Vec<_>=read.unwrap_or(rows).iter().map(|row|{let mut item=json!({"kind":row["kind"].as_str().unwrap_or(""),"content":row["content"].as_str().unwrap_or("")});for key in ["address","time","state"]{if row[key].as_str().is_some_and(|s|!s.is_empty()){item[key]=row[key].clone();}}item}).collect();
    let state = state.filter(|s| !s.is_empty()).unwrap_or_else(|| {
        shown
            .last()
            .and_then(|row| row["state"].as_str())
            .filter(|s| !s.is_empty())
            .unwrap_or("asked")
    });
    Representation {
        facts: json!({"state":state,"seq":seq,"rows":shown})
            .as_object()
            .unwrap()
            .clone(),
        links: Vec::new(),
    }
}
pub fn page_document(page: &Representation) -> Value {
    let mut facts = page.facts.clone();
    let details = facts.remove("details").unwrap_or(json!({}));
    let mut links = crate::Object::new();
    for link in &page.links {
        let mut item = json!({"pointer":link.resource_id,"handle":link.handle});
        if !link.method.is_empty() {
            item["method"] = json!(link.method);
        }
        if !link.params_json.is_empty() {
            item["params"] =
                serde_json::from_str(&link.params_json).unwrap_or(json!(link.params_json));
        }
        if !link.href.is_empty() {
            item["href"] = json!(link.href);
        }
        if let Some(extra) = details[&link.relation].as_object() {
            item.as_object_mut().unwrap().extend(extra.clone());
        }
        links.insert(link.relation.clone(), item);
    }
    facts.insert("_links".into(), Value::Object(links));
    Value::Object(facts)
}
pub fn allowed_pointers(page: &Representation) -> Vec<String> {
    page.links
        .iter()
        .map(|link| link.resource_id.clone())
        .collect()
}
