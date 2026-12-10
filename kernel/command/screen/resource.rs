use crate::{
    Result,
    command::{
        parser::{parse, usage},
        runtime::KernelRuntime,
    },
    hypermedia::http_server::ResourceServer,
};
use serde_json::{Value, json};
pub fn run(runtime: &mut KernelRuntime, args: &[String]) -> Result<Value> {
    if args.first().map(String::as_str) != Some("serve") {
        return Err(usage("usage: resource serve [--host 127.0.0.1] [--port 0]"));
    }
    let parsed = parse(&args[1..], &[("host", "str"), ("port", "int")])?;
    if !parsed.position.is_empty() || parsed.body.is_some() {
        return Err(usage("usage: resource serve"));
    }
    let port = parsed.options["port"].as_i64().unwrap_or(0);
    if !(0..=65535).contains(&port) {
        return Err(usage("Port must be in 0-65535"));
    }
    let server = ResourceServer::bind(
        &runtime.root,
        "",
        parsed.options["host"].as_str().unwrap_or("127.0.0.1"),
        port as u16,
    )?;
    let address = json!({"host":server.host,"port":server.port});
    runtime.emit("resource.started", address.clone(), None, "");
    if runtime.background_services {
        runtime
            .resource_servers
            .push(crate::hypermedia::http_server::HostedResourceServer::start(
                server,
            ));
        return Ok(address);
    }
    let stopping = server.stopping.clone();
    let _ = ctrlc::set_handler(move || stopping.store(true, std::sync::atomic::Ordering::Relaxed));
    server.serve()?;
    Ok(Value::Null)
}
