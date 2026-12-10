use crate::{KernelError, Result};
use serde_json::{Value, json};
use std::io::{BufRead, Write};
pub fn command_result(result: Result<Value>, thread: &str, call_id: Option<&Value>) -> Value {
    let (mut value, error, error_type) = match result {
        Ok(value) => (value, String::new(), String::new()),
        Err(error) => (Value::Null, error.message, error.code),
    };
    let mut reply = json!({"event":"command_result","result":value.take(),"error":error});
    if !thread.is_empty() {
        reply["thread"] = json!(thread);
    }
    if let Some(id) = call_id {
        reply["call_id"] = id.clone();
        if !error_type.is_empty() {
            reply["error_type"] = json!(error_type);
        }
    }
    reply
}
pub fn serve<R: BufRead, W: Write>(
    mut input: R,
    mut output: W,
    adapter: &mut dyn super::adapter::CapabilityAdapter,
) -> Result<()> {
    let mut first = String::new();
    if input.read_line(&mut first)? == 0 {
        return Ok(());
    }
    let startup: Value = serde_json::from_str(&first)?;
    if !startup["activation"].is_object() {
        return Err(KernelError::value(
            "The startup message does not name this capability",
        ));
    }
    adapter.initialize(&startup["activation"])?;
    writeln!(
        output,
        "{}",
        json!({"event":"ready","pid":startup["activation"]["pid"]})
    )?;
    output.flush()?;
    for line in input.lines() {
        let request: Value = serde_json::from_str(&line?)?;
        if request["operation"] == "shutdown" {
            break;
        }
        let reply = if request["operation"] == "ping" {
            json!({"event":"pong","pid":startup["activation"]["pid"],"seq":request["seq"],"channel":request["channel"]})
        } else {
            match adapter.handle(&request) {
                Ok(result) => json!({"event":"result","result":result}),
                Err(error) => {
                    json!({"event":"error","error":error.message,"error_type":error.code})
                }
            }
        };
        writeln!(output, "{reply}")?;
        output.flush()?;
    }
    adapter.shutdown()
}
