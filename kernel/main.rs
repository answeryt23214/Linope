use linope_kernel::{
    command::{
        events::{CommandResult, EventSink, KernelEvent, NullEventSink},
        runtime::KernelRuntime,
    },
    process::process_creat::instances::repo_root,
};
use std::sync::Arc;
struct ResourceReporter;
impl EventSink for ResourceReporter {
    fn emit(&self, event: KernelEvent) {
        if event.kind == "resource.started" {
            println!(
                "{}",
                CommandResult {
                    value: serde_json::Value::Object(event.data),
                    error: None
                }
                .payload()
            );
        }
    }
}
fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let result = (|| {
        let root = repo_root()?;
        let cwd = std::env::current_dir()?;
        if args.first().map(String::as_str) == Some("server") {
            linope_kernel::command::server::serve(root, cwd)?;
            return Ok(None);
        }
        let resource = args.starts_with(&["resource".into(), "serve".into()]);
        let sink: Arc<dyn EventSink> = if resource {
            Arc::new(ResourceReporter)
        } else {
            Arc::new(NullEventSink)
        };
        let mut runtime = KernelRuntime::new(root, cwd, sink)?;
        let value = linope_kernel::command::dispatch::run(&mut runtime, &args)?;
        if resource
            || args
                .first()
                .is_some_and(|arg| ["session", "terminal"].contains(&arg.as_str()))
        {
            Ok(None)
        } else {
            Ok(Some(value))
        }
    })();
    match result {
        Ok(None) => {}
        Ok(Some(value)) => println!("{}", CommandResult { value, error: None }.payload()),
        Err(error) => {
            println!(
                "{}",
                CommandResult {
                    value: serde_json::Value::Null,
                    error: Some(error)
                }
                .payload()
            );
            std::process::exit(2);
        }
    }
}
