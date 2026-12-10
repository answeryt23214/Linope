use crate::{
    Result,
    command::{parser::usage, runtime::KernelRuntime},
};
use serde_json::{Value, json};
pub fn run(runtime: &mut KernelRuntime, args: &[String]) -> Result<Value> {
    if args.len() != 2 || args[0] != "env" {
        return Err(usage("usage: load env <path>"));
    }
    let path = crate::environment::mount::from_base(&runtime.cwd, std::path::Path::new(&args[1]))?;
    if !path.is_file() {
        return Err(usage(format!(
            "Env file does not exist: {}",
            path.display()
        )));
    }
    runtime.env_file = path.to_string_lossy().into();
    Ok(json!({"env_file":path}))
}
