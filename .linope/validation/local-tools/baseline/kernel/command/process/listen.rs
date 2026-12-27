use crate::{
    Result,
    command::grammar::parser::{body_value, usage},
};
use serde_json::Value;

#[derive(Debug, PartialEq)]
pub(crate) struct PromptFile {
    pub path: String,
    pub place: Option<usize>,
    pub replace: bool,
    pub seconds: Option<i64>,
}
impl PromptFile {
    fn parse(raw: &str, seconds: Option<i64>) -> Result<Self> {
        let raw = raw.trim();
        let replace = raw.ends_with(" !");
        let mut path = raw.strip_suffix(" !").unwrap_or(raw).trim();
        let mut place = None;
        if let Some((number, tail)) = path.split_once(char::is_whitespace)
            && number
                .trim_start_matches(['+', '-'])
                .chars()
                .all(|c| c.is_ascii_digit())
        {
            place = Some(
                number
                    .parse::<usize>()
                    .ok()
                    .filter(|n| *n > 0)
                    .ok_or_else(|| usage("Position starts at 1"))?,
            );
            path = tail.trim();
        }
        for quote in ['"', '\''] {
            if let Some(inner) = path.strip_prefix(quote).and_then(|s| s.strip_suffix(quote)) {
                path = inner;
                break;
            }
        }
        if path.is_empty() || path.contains(['\r', '\n', '\0']) {
            return Err(usage("Expected one prompt file path"));
        }
        Ok(Self {
            path: path.to_owned(),
            place,
            replace,
            seconds,
        })
    }
}
#[derive(Debug, PartialEq)]
pub(crate) enum Payload {
    Prompt(PromptFile),
    Message {
        kind: String,
        selector: String,
        with_model: bool,
        body: Value,
    },
}
#[derive(Debug, PartialEq)]
pub(crate) struct Load {
    pub pid: String,
    pub payload: Payload,
}

pub(crate) fn parse_load(kind: &str, pid: &str, tail: &[&str]) -> Result<Load> {
    let split = tail
        .iter()
        .position(|s| *s == "--")
        .ok_or_else(|| usage("usage: load tool <pid> [with model [range] | no model] -- <body>"))?;
    let options = &tail[..split];
    // Reserved markers must never turn a file path into a model question.
    let extra = match options {
        ["with" | "no", "model", extra @ ..] => extra,
        _ => options,
    };
    let raw = tail[split + 1..].join(" ");
    let payload = match extra {
        ["forever" | "fe"] if kind == "tool" => Payload::Prompt(PromptFile::parse(&raw, None)?),
        ["for", duration] if kind == "tool" => {
            Payload::Prompt(PromptFile::parse(&raw, Some(duration_seconds(duration)?))?)
        }
        ["forever" | "fe" | "for" | "times" | "once", ..] => {
            return Err(usage(
                "Use load tool <pid> forever | for <duration> -- [position] <file> [!]",
            ));
        }
        _ => {
            let selector = match options {
                [] | ["no", "model"] => String::new(),
                ["with", "model", extra @ ..] => extra.join(" "),
                _ => return Err(usage("Invalid load options")),
            };
            Payload::Message {
                kind: kind.into(),
                selector,
                with_model: kind == "tool" && matches!(options, ["with", "model", ..]),
                body: body_value(&raw),
            }
        }
    };
    Ok(Load {
        pid: pid.into(),
        payload,
    })
}

pub fn parse_pid(text: &str) -> Result<i64> {
    text.parse::<i64>()
        .ok()
        .filter(|pid| *pid > 0)
        .ok_or_else(|| usage("Write the full pid"))
}

pub fn duration_seconds(raw: &str) -> Result<i64> {
    let normalized = raw.trim().to_lowercase();
    let raw = normalized.as_str();
    let split = raw
        .find(|ch: char| !ch.is_ascii_digit())
        .ok_or_else(|| usage("Bad duration"))?;
    let number = raw[..split]
        .parse::<i64>()
        .map_err(|_| usage("Bad duration"))?;
    let factor = match &raw[split..] {
        "s" | "sec" | "second" | "seconds" => 1,
        "m" | "min" | "minute" | "minutes" => 60,
        "h" | "hour" | "hours" => 3600,
        "d" | "day" | "days" => 86400,
        "w" | "week" | "weeks" => 604800,
        _ => return Err(usage("Bad duration")),
    };
    number
        .checked_mul(factor)
        .filter(|n| *n > 0)
        .ok_or_else(|| usage("Bad duration"))
}
