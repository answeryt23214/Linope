//! One grammar for terminal text and pre-tokenized native / desktop arguments.
use super::parser::{self, usage};
use crate::Result;
use crate::command::log::{self, trace};
use crate::command::model::{self, cores, run};
use crate::command::process::{self, ask, listen::parse_load, ping, show, stop};
use crate::command::service::{self, load};
use crate::command::{file, process::listen::Load};
use serde_json::Value;

pub fn commands() -> Vec<&'static str> {
    vec![
        "create", "load", "ask", "ping", "list", "show", "trace", "process", "model", "memory",
        "service", "resource", "log",
    ]
}

#[derive(Debug, PartialEq)]
pub(crate) enum Command {
    Help,
    Create(Vec<String>),
    Environment(String),
    Memory(Vec<String>),
    Cores(usize),
    Start { args: Vec<String>, model: bool },
    ModelRun(Value),
    Models,
    List,
    Stop { pid: String, started: String },
    Ping(String),
    Show { pid: String, selector: String },
    Load(Load),
    Ask { pid: String, body: String },
    Trace(i64),
    Log(Option<i64>),
    ServiceStart(Vec<String>),
    ServiceLoad { id: i64, body: String },
    Resource(Vec<String>),
}

fn arguments(text: &str) -> Result<Vec<String>> {
    let text = text.trim_start();
    let head = text.strip_prefix("linope ").unwrap_or(text).trim_start();
    let mut argv = if head.starts_with("create ") {
        parser::tokenize(head)?
    } else {
        parser::split_line(head)?
    };
    if argv.starts_with(&["model".into(), "run".into()])
        && let Some(position) = argv.iter().position(|word| word == "--")
        && let Some(body) = argv.get_mut(position + 1)
        && body.starts_with(['\'', '"'])
    {
        let parts = parser::tokenize(body)?;
        if parts.len() == 1 {
            *body = parts[0].clone();
        }
    }
    Ok(argv)
}

pub(crate) fn parse(params: &Value) -> Result<Command> {
    use Command::*;
    let args: Vec<String> = match (params.get("text"), params.get("argv")) {
        (Some(Value::String(line)), None) => arguments(line)?,
        (None, Some(argv)) => serde_json::from_value(argv.clone())?,
        _ => return Err(usage("Supply either text or argv")),
    };
    let args = args
        .strip_prefix(&[String::from("linope")])
        .unwrap_or(&args);
    let words: Vec<_> = args.iter().map(String::as_str).collect();
    Ok(match words.as_slice() {
        ["help" | "--help" | "-h"] => Help,
        ["create", _, ..] => Create(args[1..].to_vec()),
        ["load", "env", path] => Environment(file::env::parse(path)),
        ["memory", "backend", ..] => Memory(args[1..].to_vec()),
        ["model", "cores", count] => Cores(cores::parse(count)?),
        ["model", "use", ..] => Start {
            args: args[2..].to_vec(),
            model: true,
        },
        ["process", "start", ..] => Start {
            args: args[2..].to_vec(),
            model: false,
        },
        ["model", "run", "--", body @ ..] if !body.is_empty() => ModelRun(run::parse(body)),
        ["model", "list"] => {
            model::list::recognize();
            Models
        }
        ["process", "list"] | ["list"] => {
            process::list::recognize();
            List
        }
        ["process", "stop", pid, started] => Stop {
            pid: stop::parse(pid),
            started: (*started).into(),
        },
        ["process", "stop", pid] => Stop {
            pid: stop::parse(pid),
            started: String::new(),
        },
        ["ping", pid] => Ping(ping::parse(pid)),
        ["process", "show", pid, tail @ ..] | ["show", pid, tail @ ..] => {
            let shown = show::parse(pid, tail);
            Show {
                pid: shown.pid,
                selector: shown.selector,
            }
        }
        ["load", kind, pid, tail @ ..] if !matches!(*kind, "message" | "env") => {
            Load(parse_load(kind, pid, tail)?)
        }
        ["ask", pid, "--", body @ ..] if !body.is_empty() => {
            let asked = ask::parse(pid, body);
            Ask {
                pid: asked.pid,
                body: asked.body,
            }
        }
        ["trace", pid] | ["process", "trace", pid] => Trace(trace::parse(pid)?),
        ["log"] => Log(log::parse(None)?),
        ["log", "runtime", ..] => {
            return Err(usage("Use the diagnostic view for runtime logs"));
        }
        ["log", pid] => Log(log::parse(Some(pid))?),
        ["service", "start", pids @ ..] if !pids.is_empty() => {
            ServiceStart(service::start::parse(&args[2..]))
        }
        ["service", "load", id, "--", body @ ..] if !body.is_empty() => {
            let loaded = load::parse(id, body)?;
            ServiceLoad {
                id: loaded.id,
                body: loaded.body,
            }
        }
        ["resource", ..] => Resource(args[1..].to_vec()),
        [] => return Err(usage("missing_command")),
        _ => return Err(usage("Unknown command or invalid arguments")),
    })
}
