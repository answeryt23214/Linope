use crate::command::grammar::parser::body_value;
use serde_json::Value;

pub(crate) fn parse(body: &[&str]) -> Value {
    body_value(&body.join(" "))
}
