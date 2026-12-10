use crate::{
    Result,
    command::{parser::usage, runtime::KernelRuntime},
};
use serde_json::{Value, json};
pub fn run(runtime: &KernelRuntime, args: &[String]) -> Result<Value> {
    if args.first().map(String::as_str) != Some("backend") {
        return Err(usage(
            "usage: memory backend [memory | local --path <folder>]",
        ));
    }
    let (name, path) = if args.len() == 1 {
        crate::resource::memory::backends::configured_backend(&runtime.cwd)?
    } else {
        let name = &args[1];
        let path = match name.as_str() {
            "memory" if args.len() == 2 => String::new(),
            "local" if args.len() == 4 && args[2] == "--path" && !args[3].trim().is_empty() => {
                std::fs::create_dir_all(runtime.cwd.join(&args[3]))?;
                args[3].clone()
            }
            _ => {
                return Err(usage(
                    "usage: memory backend [memory | local --path <folder>]",
                ));
            }
        };
        crate::resource::memory::backends::write_backend_config(name, &path, &runtime.cwd)?;
        (name.clone(), path)
    };
    Ok(json!({"backend":name,"path":path}))
}
