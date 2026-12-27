use crate::{Result, command::process::listen::parse_pid};
use serde_json::{Value, json};

pub(crate) fn parse(pid: Option<&str>) -> Result<Option<i64>> {
    match pid {
        None => Ok(None),
        Some(pid) => Ok(Some(parse_pid(pid)?)),
    }
}

pub fn runtime_params(args: &[String]) -> Result<Value> {
    let mut params = json!({"view": "diagnostic", "limit": 100});
    let mut i = 0;
    while i < args.len() {
        let key = args[i].as_str();
        let value = args.get(i + 1).map(String::as_str);
        match key {
            "--request" | "--request-id" => {
                params["request_id"] = json!(value.unwrap_or(""));
                i += 2;
            }
            "--pid" => {
                params["pid"] = json!(parse_pid(value.unwrap_or(""))?);
                i += 2;
            }
            "--instance" => {
                params["instance_id"] = json!(value.unwrap_or(""));
                i += 2;
            }
            "--keyword" | "--q" => {
                params["keyword"] = json!(value.unwrap_or(""));
                i += 2;
            }
            "--limit" => {
                params["limit"] = json!(value.unwrap_or("100").parse::<u64>().unwrap_or(100));
                i += 2;
            }
            other if other.starts_with("--") => {
                return Err(crate::command::grammar::parser::usage(format!(
                    "Unknown log runtime option: {other}"
                )));
            }
            _ => i += 1,
        }
    }
    Ok(params)
}

pub fn is_runtime_query(args: &[String]) -> bool {
    args.first().map(String::as_str) == Some("log")
        && args.get(1).map(String::as_str) == Some("runtime")
}
