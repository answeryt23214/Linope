use crate::{
    Result,
    command::{parser::usage, runtime::KernelRuntime},
};
use serde_json::{Value, json};
pub fn commands() -> Vec<&'static str> {
    vec![
        "create", "load", "ask", "ping", "list", "show", "trace", "process", "model", "memory",
        "service", "resource", "log", "session", "terminal",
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
        "session" | "terminal" => {
            if !args.is_empty() {
                return Err(usage("usage: session"));
            }
            let status = std::process::Command::new(crate::environment::sandbox_vocab::python())
                .args(["-m", "capability.session.terminal"])
                .env("PYTHONPATH", &runtime.root)
                .env("LINOPE_KERNEL", std::env::current_exe()?)
                .status()?;
            Ok(json!({"exit_code":status.code().unwrap_or(1)}))
        }
        "call" if args.first().map(String::as_str) == Some("--") => {
            let call = serde_json::from_str(&args[1..].join(" "))?;
            runtime.call(None, &call)
        }
        _ => Err(usage("unknown_command")),
    }
}
