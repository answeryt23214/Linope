use crate::{
    Result,
    command::{parser::usage, runtime::KernelRuntime},
    process::resource_record::RecordStatus,
    services::collection::ServiceBook,
};
use serde_json::{Value, json};
pub fn run(runtime: &mut KernelRuntime, args: &[String]) -> Result<Value> {
    let book = ServiceBook {
        path: runtime.cwd.join(".linope/services.json"),
    };
    match args.first().map(String::as_str) {
        Some("start") if args.len() > 1 => {
            let pids = args[1..]
                .iter()
                .map(|s| super::process::listen::parse_pid(s))
                .collect::<Result<Vec<_>>>()?;
            let mut lines = Vec::new();
            for pid in &pids {
                let record = runtime
                    .book
                    .records
                    .get(pid)
                    .filter(|r| {
                        r.status == RecordStatus::Ready
                            && crate::process::process_manager::liveness::process_matches(
                                *pid, &r.started,
                            )
                    })
                    .ok_or_else(|| {
                        crate::KernelError::value(format!("No such open process: {pid}"))
                    })?;
                lines.push(json!({"pid":pid,"capability":record.capability_id}));
            }
            let group = book.add(pids)?;
            Ok(json!({"service_id":group.service_id,"processes":lines}))
        }
        Some("load") if args.len() >= 4 && args[2] == "--" => {
            let id = super::process::listen::parse_pid(&args[1])?;
            let group = book
                .get(id)?
                .ok_or_else(|| crate::KernelError::value(format!("No such service: {id}")))?;
            let pid = group
                .pids
                .into_iter()
                .filter(|pid| runtime.alive(*pid))
                .min()
                .ok_or_else(|| crate::KernelError::value("This service has no open process"))?;
            runtime.load(pid, "tool", json!(args[3..].join(" ")), "", true)
        }
        _ => Err(usage(
            "usage: service start <pid> ... | service load <id> -- <body>",
        )),
    }
}
