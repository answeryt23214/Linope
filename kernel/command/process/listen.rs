use crate::{
    Result,
    command::{
        parser::{body_value, usage},
        runtime::KernelRuntime,
    },
    scheduler::access,
};
use serde_json::{Value, json};
use std::path::Path;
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
pub fn run(runtime: &mut KernelRuntime, args: &[String]) -> Result<Value> {
    let Some(command) = args.first() else {
        return Err(usage("missing_command"));
    };
    match command.as_str() {
        "list" if args.len() == 1 => runtime.list(),
        "show" if args.len() >= 2 => {
            let pid = parse_pid(&args[1])?;
            runtime.show(pid, &args[2..].join(" "))
        }
        "trace" if args.len() == 2 => {
            let pid = parse_pid(&args[1])?;
            Ok(json!(
                crate::trace::activity::ActivityLog {
                    path: runtime
                        .book
                        .ledger
                        .as_ref()
                        .unwrap()
                        .with_file_name("activity.jsonl")
                }
                .for_process(pid)?
            ))
        }
        "ping" if args.len() == 2 => {
            let pid = runtime.choose(&args[1])?;
            runtime.ping(pid)
        }
        "ask" => {
            if args.len() < 4 || args[2] != "--" {
                return Err(usage("usage: ask <peer pid> -- <task>"));
            }
            let receiver = runtime.choose(&args[1])?;
            let senders: Vec<_> = runtime
                .processes
                .keys()
                .copied()
                .filter(|pid| *pid != receiver && runtime.alive(*pid))
                .collect();
            if senders.len() != 1 {
                return Err(usage("A task needs exactly one sender"));
            }
            let sender = senders[0];
            let body = args[3..].join(" ");
            runtime.remember(receiver, "user", &body, "")?;
            runtime.note(sender, "with", &receiver.to_string(), "task")?;
            runtime.note(receiver, "with", &sender.to_string(), "task")?;
            let result = runtime.ask(
                receiver,
                json!({"operation":"load","kind":"message","body":body,"pid":receiver}),
            );
            runtime.note(sender, "sleeping", "", "")?;
            runtime.note(receiver, "sleeping", "", "")?;
            let reply = result?;
            runtime.remember(
                receiver,
                "model",
                &crate::command::runtime::output_text(&reply["result"]),
                "",
            )?;
            runtime.remember(
                sender,
                "other",
                &crate::command::runtime::output_text(&reply["result"]),
                "",
            )?;
            Ok(reply["result"].clone())
        }
        "load" => {
            let split = args
                .iter()
                .position(|s| s == "--")
                .ok_or_else(|| usage("usage: load tool <full pid> -- <body>"))?;
            if split < 3 || args[1] == "message" {
                return Err(usage("usage: load tool <full pid> -- <body>"));
            }
            let pid = runtime.choose(&args[2])?;
            let mut tail = &args[3..split];
            let with_model = tail.starts_with(&["with".into(), "model".into()]);
            if with_model || tail.starts_with(&["no".into(), "model".into()]) {
                tail = &tail[2..];
            }
            let body = args[split + 1..].join(" ");
            let term = if tail
                .first()
                .is_some_and(|s| ["forever", "fe"].contains(&s.as_str()))
            {
                if tail.len() != 1 {
                    return Err(usage("usage: load tool <pid> forever -- <path>"));
                }
                Some(None)
            } else if tail.first().is_some_and(|s| s == "for") {
                if tail.len() != 2 {
                    return Err(usage("usage: load tool <pid> for <duration> -- <path>"));
                }
                Some(Some(duration_seconds(&tail[1])?))
            } else {
                None
            };
            if let Some(term) = term {
                let (path, place, replace) = prompt_file(&runtime.cwd, &body)
                    .ok_or_else(|| usage(format!("No such file: {body}")))?;
                let text = std::fs::read_to_string(&path)?;
                let grants = runtime.grants(pid);
                let until = term
                    .map(|seconds| {
                        (chrono::Utc::now() + chrono::Duration::seconds(seconds)).to_rfc3339()
                    })
                    .unwrap_or_default();
                access::keep_memory_system(
                    &mut runtime.pool,
                    &grants,
                    &text,
                    &path.to_string_lossy(),
                    if replace { None } else { place },
                    replace,
                    &until,
                )?;
                return Ok(Value::Null);
            }
            let selector = tail.join(" ");
            if !selector.is_empty() && !with_model {
                return Err(usage(
                    "usage: load tool <pid> with model <address> -- <question>",
                ));
            }
            runtime.load(pid, &args[1], body_value(&body), &selector, with_model)
        }
        _ => Err(usage(format!("Bad {command} usage"))),
    }
}
pub fn parse_pid(text: &str) -> Result<i64> {
    text.parse::<i64>()
        .ok()
        .filter(|pid| *pid > 0)
        .ok_or_else(|| usage("Write the full pid"))
}
fn prompt_file(cwd: &Path, body: &str) -> Option<(std::path::PathBuf, Option<usize>, bool)> {
    if body.contains(['\n', '\r']) {
        return None;
    }
    let mut raw = body.trim();
    let replace = raw.ends_with(" !");
    if replace {
        raw = raw[..raw.len() - 2].trim();
    }
    let mut place = None;
    if let Some((number, tail)) = raw.split_once(' ')
        && let Ok(number) = number.parse::<usize>()
        && number > 0
    {
        place = Some(number);
        raw = tail.trim();
    }
    let path = crate::environment::mount::from_base(cwd, Path::new(raw)).ok()?;
    if !path.is_file()
        || !path.extension().is_some_and(|ext| {
            ["md", "txt", "json"].contains(&ext.to_str().unwrap_or("").to_lowercase().as_str())
        })
    {
        return None;
    }
    Some((
        crate::environment::mount::canonical(&path).ok()?,
        place,
        replace,
    ))
}
