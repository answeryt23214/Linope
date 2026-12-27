use crate::{KernelError, Result};
use serde_json::{Value, json};
use std::collections::BTreeMap;
pub fn usage(message: impl Into<String>) -> KernelError {
    KernelError::new("UsageError", message)
}
pub fn tokenize(text: &str) -> Result<Vec<String>> {
    let mut words = Vec::new();
    let mut word = String::new();
    let mut quote = None;
    let mut started = false;
    let mut chars = text.chars().peekable();
    while let Some(ch) = chars.next() {
        match (quote, ch) {
            (Some('\''), '\'') => quote = None,
            (Some('"'), '"') => quote = None,
            (Some('\''), _) => word.push(ch),
            (_, '\\') => {
                let next = chars.next().ok_or_else(|| usage("No escaped character"))?;
                if quote == Some('"') && !['"', '\\'].contains(&next) {
                    word.push('\\');
                }
                word.push(next);
                started = true;
            }
            (None, '\'' | '"') => {
                quote = Some(ch);
                started = true;
            }
            (None, c) if c.is_whitespace() => {
                if started {
                    words.push(std::mem::take(&mut word));
                    started = false;
                }
            }
            _ => {
                word.push(ch);
                started = true;
            }
        }
    }
    if quote.is_some() {
        return Err(usage("No closing quotation"));
    }
    if started {
        words.push(word);
    }
    Ok(words)
}
pub fn split_line(text: &str) -> Result<Vec<String>> {
    if let Some((head, body)) = text.split_once(" -- ") {
        let mut argv = tokenize(head)?;
        argv.push("--".into());
        argv.push(body.into());
        Ok(argv)
    } else {
        tokenize(text)
    }
}
pub fn quote(text: &str) -> String {
    format!("'{}'", text.replace('\'', "'\"'\"'"))
}
pub struct Invocation {
    pub position: Vec<String>,
    pub options: BTreeMap<String, Value>,
    pub body: Option<String>,
    pub env_file: String,
    pub env_keys: Vec<String>,
    pub as_json: bool,
}
pub fn parse(argv: &[String], flags: &[(&str, &str)]) -> Result<Invocation> {
    let mut known: BTreeMap<String, String> =
        [("env-file", "str"), ("env", "repeat"), ("json", "bool")]
            .into_iter()
            .chain(flags.iter().copied())
            .map(|(k, v)| (k.into(), v.into()))
            .collect();
    let mut options: BTreeMap<String, Value> = known
        .iter()
        .map(|(key, kind)| {
            (
                key.clone(),
                match kind.as_str() {
                    "repeat" => json!([]),
                    "bool" => json!(false),
                    _ => Value::Null,
                },
            )
        })
        .collect();
    let split = argv.iter().position(|s| s == "--");
    let body = split.map(|n| argv[n + 1..].join(" "));
    let head = &argv[..split.unwrap_or(argv.len())];
    let mut position = Vec::new();
    let mut index = 0;
    while index < head.len() {
        let token = &head[index];
        if !token.starts_with("--") {
            position.push(token.clone());
            index += 1;
            continue;
        }
        let (name, inline) = token[2..]
            .split_once('=')
            .map_or((&token[2..], None), |(n, v)| (n, Some(v)));
        let kind = known
            .get_mut(name)
            .ok_or_else(|| usage(format!("Unknown option: --{name}")))?;
        if kind == "bool" {
            if inline.is_some() {
                return Err(usage(format!("--{name} takes no value")));
            }
            options.insert(name.into(), json!(true));
            index += 1;
            continue;
        }
        let raw = if let Some(raw) = inline {
            index += 1;
            raw.to_owned()
        } else {
            if index + 1 >= head.len() || head[index + 1].starts_with("--") {
                return Err(usage(format!("--{name} needs a value")));
            }
            index += 2;
            head[index - 1].clone()
        };
        let value = match kind.as_str() {
            "int" => json!(
                raw.parse::<i64>()
                    .map_err(|_| usage(format!("--{name} needs an integer")))?
            ),
            "float" => json!(
                raw.parse::<f64>()
                    .map_err(|_| usage(format!("--{name} needs a number")))?
            ),
            _ => json!(raw),
        };
        if kind == "repeat" {
            options
                .get_mut(name)
                .unwrap()
                .as_array_mut()
                .unwrap()
                .push(value);
        } else {
            options.insert(name.into(), value);
        }
    }
    let env_file = options
        .remove("env-file")
        .and_then(|v| v.as_str().map(str::to_owned))
        .unwrap_or_default();
    let env_keys: Vec<String> = serde_json::from_value(options.remove("env").unwrap())?;
    for key in &env_keys {
        if key.trim().is_empty() || key.contains(['=', '\0']) {
            return Err(usage(
                "The command names the key only; the value stays in the env file",
            ));
        }
    }
    if !env_keys.is_empty() && env_file.is_empty() {
        return Err(usage("No env file given; cannot select keys"));
    }
    let as_json = options.remove("json").unwrap().as_bool().unwrap();
    Ok(Invocation {
        position,
        options,
        body,
        env_file,
        env_keys,
        as_json,
    })
}
pub fn changes(values: Option<&Value>) -> Result<Vec<(String, String)>> {
    values
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .map(|value| {
            let raw = value.as_str().unwrap_or("");
            let (topic, body) = raw
                .split_once('=')
                .ok_or_else(|| usage("change is written as --change topic=value"))?;
            if topic.is_empty() {
                return Err(usage("change is written as --change topic=value"));
            }
            Ok((topic.into(), body.into()))
        })
        .collect()
}
pub fn body_value(text: &str) -> Value {
    if text.trim_start().starts_with(['{', '[']) {
        serde_json::from_str(text).unwrap_or(json!(text))
    } else {
        json!(text)
    }
}
