use super::{link::Link, representation::Representation};
pub fn representation_for_file(path: &str, handle: &str) -> Representation {
    Representation {
        facts: serde_json::json!({"path":path})
            .as_object()
            .unwrap()
            .clone(),
        links: vec![Link::new("self", path, handle)],
    }
}
