use crate::{
    Result,
    command::{
        parser::{body_value, changes, parse, usage},
        runtime::KernelRuntime,
    },
};
use serde_json::Value;
use std::sync::Arc;
pub fn run(runtime: &mut KernelRuntime, args: &[String]) -> Result<Value> {
    let Some((sub, tail)) = args.split_first() else {
        return Err(usage("usage: model cores|use|run"));
    };
    match sub.as_str() {
        "cores" => {
            let parsed = parse(tail, &[])?;
            if parsed.position.len() != 1 || parsed.body.is_some() {
                return Err(usage("usage: model cores <count>"));
            }
            if runtime.drive.busy() {
                return Err(crate::KernelError::runtime("model_cores_busy"));
            }
            let count = parsed.position[0]
                .parse::<usize>()
                .map_err(|_| usage("Model core count must be an integer"))?;
            runtime.drive.cores.set_count(count)
        }
        "use" => {
            let parsed = parse(tail, &[("change", "repeat")])?;
            if parsed.position.len() != 1 || parsed.body.is_some() {
                return Err(usage("usage: model use <card>"));
            }
            runtime.drive.cores.use_card(
                &parsed.position[0],
                &changes(parsed.options.get("change"))?,
                &runtime.env_file,
            )
        }
        "run" => {
            let parsed = parse(tail, &[])?;
            if !parsed.position.is_empty() || parsed.body.is_none() {
                return Err(usage("usage: model run -- <body>"));
            }
            let sink = runtime.sink.clone();
            let request_id = runtime.request_id.clone();
            let peer = runtime.peer.clone();
            let result = runtime.drive.cores.run(
                &body_value(parsed.body.as_ref().unwrap()),
                Some(Arc::new(move |notice| {
                    if ![Some("model.delta"), Some("model.reasoning.delta")]
                        .contains(&notice["kind"].as_str())
                    {
                        return;
                    }
                    let mut data = notice.as_object().cloned().unwrap_or_default();
                    let kind = data.remove("kind").unwrap().as_str().unwrap().to_owned();
                    let mut event = crate::command::events::KernelEvent::new(kind, data);
                    event.request_id = request_id.clone();
                    if let Some((pid, thread)) = &peer {
                        event.pid = Some(*pid);
                        event.turn_id = thread.clone();
                    }
                    sink.emit(event);
                })),
            );
            match &result {
                Ok(value) => runtime.journal(serde_json::json!({"kind":"model","pid":runtime.peer.as_ref().map(|peer|peer.0),"text":super::runtime::output_text(value)})),
                Err(error) => runtime.journal(serde_json::json!({"kind":"model","pid":runtime.peer.as_ref().map(|peer|peer.0),"error":error.message})),
            }
            result
        }
        _ => Err(usage("usage: model cores|use|run")),
    }
}
