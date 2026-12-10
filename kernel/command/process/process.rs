use crate::{
    Result,
    command::{parser::usage, runtime::KernelRuntime},
};
use serde_json::Value;
pub fn run(runtime: &mut KernelRuntime, args: &[String]) -> Result<Value> {
    let Some((sub, tail)) = args.split_first() else {
        return Err(usage("usage: process start|list|show|trace"));
    };
    match sub.as_str() {
        "start" => super::start::run(runtime, tail),
        "list" | "show" | "trace" => {
            let mut args = vec![sub.clone()];
            args.extend_from_slice(tail);
            super::talk::run(runtime, &args)
        }
        _ => Err(usage("usage: process start|list|show|trace")),
    }
}
