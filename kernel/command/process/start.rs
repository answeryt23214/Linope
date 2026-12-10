use crate::{
    Result,
    command::{
        parser::{changes, parse, usage},
        runtime::KernelRuntime,
    },
};
use serde_json::{Value, json};
pub fn run(runtime: &mut KernelRuntime, args: &[String]) -> Result<Value> {
    let invocation = parse(
        args,
        &[
            ("change", "repeat"),
            ("count", "int"),
            ("share", "repeat"),
            ("with", "repeat"),
            ("once", "bool"),
            ("ping", "bool"),
            ("cwd", "str"),
            ("max-runtime-seconds", "float"),
        ],
    )?;
    if invocation.position.len() != 1 || invocation.body.is_some() {
        return Err(usage("usage: process start <capability>"));
    }
    let name = &invocation.position[0];
    if name.starts_with("model.") {
        return Err(usage(
            "Model capabilities use `model use`, not `process start`",
        ));
    }
    let count = invocation.options["count"].as_i64().unwrap_or(1);
    if count < 1 {
        return Err(usage("Count must be at least 1"));
    }
    let changes = changes(invocation.options.get("change"))?;
    let chosen: Vec<String> = serde_json::from_value(invocation.options["with"].clone())?;
    let shared: Vec<String> = serde_json::from_value(invocation.options["share"].clone())?;
    let cwd = invocation.options["cwd"]
        .as_str()
        .map(std::path::PathBuf::from)
        .unwrap_or_else(|| runtime.cwd.clone());
    let cwd = crate::environment::mount::from_base(&runtime.cwd, &cwd)?;
    let mut env_file = if invocation.env_file.is_empty() {
        runtime.env_file.clone()
    } else {
        invocation.env_file
    };
    if !env_file.is_empty() {
        env_file =
            crate::environment::mount::from_base(&runtime.cwd, std::path::Path::new(&env_file))?
                .to_string_lossy()
                .into();
    }
    let once = invocation.options["once"] == true;
    let ping = invocation.options["ping"] == true;
    let policy = crate::environment::HostExecutionPolicy {
        max_runtime_seconds: invocation.options["max-runtime-seconds"].as_f64(),
        ..Default::default()
    };
    policy.validate()?;
    let mut created = Vec::new();
    let root = runtime.root.clone();
    for _ in 0..count {
        let pid = runtime.start(
            name,
            &changes,
            &chosen,
            crate::process::reconcile::StartOptions {
                root: &root,
                cwd: &cwd,
                shared: &shared,
                env_file: &env_file,
                env_keys: &invocation.env_keys,
                policy: policy.clone(),
            },
            once,
        )?;
        if ping && let Err(error) = runtime.ping(pid) {
            let _ = runtime.stop(pid);
            return Err(error);
        }
        created.push(json!({"pid":pid,"capability":name}));
    }
    Ok(json!({"processes":created}))
}
