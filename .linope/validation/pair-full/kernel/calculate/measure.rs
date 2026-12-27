use crate::resource::{definition::ResourceGrant, memory::token_meter::estimate_tokens};
use serde_json::Value;

pub const FALLBACK_CONTEXT_LIMIT: usize = 256_000;
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Pressure {
    pub tokens: usize,
    pub context_limit: usize,
    pub context_full: bool,
    pub channel: String,
    pub peers: usize,
    pub activity: String,
}
pub fn context_limit_from(settings: &Value) -> usize {
    settings
        .get("context_limit")
        .and_then(Value::as_u64)
        .filter(|limit| *limit > 0)
        .map_or(FALLBACK_CONTEXT_LIMIT, |limit| limit as usize)
}
pub fn count_tokens(model: &str, content: &Value) -> usize {
    if model.trim().is_empty() {
        return 0;
    }
    if content
        .as_object()
        .and_then(|obj| obj.get("url"))
        .is_some_and(|url| match url {
            Value::Null | Value::Bool(false) => false,
            Value::String(s) => !s.is_empty(),
            Value::Number(n) => n.as_f64() != Some(0.0),
            Value::Array(items) => !items.is_empty(),
            Value::Object(items) => !items.is_empty(),
            _ => true,
        })
    {
        return 85;
    }
    let Some(text) = content.as_str() else {
        return 0;
    };
    let lower = text.trim().to_lowercase();
    if lower.starts_with("data:image/")
        || (lower.starts_with("http")
            && [".png", ".jpg", ".jpeg", ".gif", ".webp"]
                .iter()
                .any(|suffix| lower.split('?').next().unwrap().ends_with(suffix)))
    {
        return 85;
    }
    estimate_tokens(text)
}
pub fn channel(grants: &[ResourceGrant]) -> String {
    grants
        .iter()
        .find(|grant| grant.kind == "network")
        .and_then(|grant| {
            grant
                .identity()
                .get("channel")
                .and_then(Value::as_str)
                .map(str::to_owned)
        })
        .unwrap_or_default()
}
pub fn measure(
    system: &str,
    context_limit: i64,
    channel: &str,
    peers: usize,
    activity: &str,
) -> Pressure {
    let tokens = estimate_tokens(system);
    let limit = if context_limit > 0 {
        context_limit as usize
    } else {
        FALLBACK_CONTEXT_LIMIT
    };
    Pressure {
        tokens,
        context_limit: limit,
        context_full: tokens >= limit,
        channel: channel.into(),
        peers,
        activity: activity.into(),
    }
}
