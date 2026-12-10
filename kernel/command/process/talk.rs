use crate::{Result, command::runtime::KernelRuntime};
use serde_json::Value;
pub fn run(runtime: &mut KernelRuntime, args: &[String]) -> Result<Value> {
    super::listen::run(runtime, args)
}
