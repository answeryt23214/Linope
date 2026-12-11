use crate::{
    Result,
    command::{parser::usage, runtime::KernelRuntime},
};
use serde_json::{Value, json};
pub fn commands() -> Vec<&'static str> {
    vec![
        "create", "load", "ask", "ping", "list", "show", "trace", "process", "model", "memory",
        "service", "resource", "log",
    ]
}
pub fn run(runtime: &mut KernelRuntime, argv: &[String]) -> Result<Value> {
    let argv = if argv.first().is_some_and(|s| s == "linope") {
        &argv[1..]
    } else {
        argv
    };
    let Some((command, args)) = argv.split_first() else {
        return Err(usage("missing_command"));
    };
    match command.as_str() {
        "help" | "--help" | "-h" => Ok(json!({"commands":commands()})),
        "create" => super::file::create::run(runtime, args),
        "load" if args.first().map(String::as_str) == Some("env") => {
            super::file::env::run(runtime, args)
        }
        "load" | "ask" | "ping" | "list" | "show" | "trace" => {
            super::process::talk::run(runtime, argv)
        }
        "process" => super::process::process::run(runtime, args),
        "model" => super::model::run(runtime, args),
        "memory" => super::memory::run(runtime, args),
        "service" => super::service::run(runtime, args),
        "resource" => super::screen::resource::run(runtime, args),
        "log" => super::log::run(runtime, args),
        _ => Err(usage("unknown_command")),
    }
}
