use crate::{
    Result,
    environment::{HostExecutionPolicy, KernelEnvironment, ProcessEnvironment},
    process::{
        declaration::ProcessDeclaration,
        process_creat::{activation::ProcessActivation, instances::CapabilityDefinition},
        process_manager::CapabilityProcess,
        resource_record::{ProcessResourceBook, held_from_grant},
    },
    resource::{compile::compile_declaration, pool::ResourcePool},
};
use serde_json::json;
use std::path::Path;
pub struct StartOptions<'a> {
    pub root: &'a Path,
    pub cwd: &'a Path,
    pub shared: &'a [String],
    pub env_file: &'a str,
    pub env_keys: &'a [String],
    pub policy: HostExecutionPolicy,
}
pub fn start(
    pool: &mut ResourcePool,
    book: &mut ProcessResourceBook,
    declaration: &ProcessDeclaration,
    definition: CapabilityDefinition,
    options: StartOptions<'_>,
) -> Result<CapabilityProcess> {
    let claim = declaration.resources.iter().find(|r| r.kind == "sandbox");
    let mode = claim
        .and_then(|r| r.call_params.get("mode"))
        .and_then(|v| v.as_str())
        .unwrap_or("workspace-write");
    let scope = claim
        .and_then(|r| r.call_params.get("scope"))
        .and_then(|v| v.as_str())
        .unwrap_or("host");
    let sandbox =
        crate::environment::sandbox_vocab::resolve_policy(options.root, mode, scope, options.cwd)?;
    let mut argv = definition.argv.clone();
    if argv.first().is_some_and(|p| p == "node")
        && argv.len() > 1
        && options.root.join(&argv[1]).is_file()
    {
        argv[1] = options.root.join(&argv[1]).to_string_lossy().into();
    }
    if scope != "host" && mode != "danger-full-access" {
        let wrapped = crate::environment::confine::host_isolator(
            options.root,
            &argv,
            &options.cwd.to_string_lossy(),
            &sandbox,
        )?;
        argv = serde_json::from_value(wrapped["argv"].clone())?;
    }
    let (mut child, input, frames) = CapabilityProcess::spawn(&argv, options.cwd, options.root)?;
    let pid = child.id() as i64;
    let result = (|| {
        book.open(pid, &definition.instance_id)?;
        let compiled = compile_declaration(declaration, pid, options.shared, &pool.registry)?;
        let grants = pool.bind(pid, &definition.instance_id, &compiled)?;
        let mut shell = ProcessEnvironment::current(pid, &definition.instance_id, options.cwd)?;
        let keys = if options.env_keys.is_empty() {
            &definition.secret_names
        } else {
            options.env_keys
        };
        if !options.env_file.is_empty() && !keys.is_empty() {
            shell.env_file = options
                .root
                .join(".linope/secrets")
                .join(pid.to_string())
                .to_string_lossy()
                .into();
            crate::environment::identity::copy_named_secrets(
                Path::new(options.env_file),
                keys,
                Path::new(&shell.env_file),
            )?;
            shell.env_file_keys = keys.to_vec();
        }
        let room =
            KernelEnvironment::build(shell, options.policy, sandbox, &definition.module_paths)?;
        let host_limits = crate::environment::host_adapter::apply_host_limits(pid, &room.policy);
        let leases = pool.store.active_for(pid);
        let held = grants
            .iter()
            .map(|g| {
                held_from_grant(
                    g,
                    leases
                        .iter()
                        .find(|l| l.resource_id == g.resource_id)
                        .unwrap(),
                )
            })
            .collect();
        book.attach(
            pid,
            compiled
                .iter()
                .map(|r| {
                    json!({"kind":r.kind,"identity":r.identity})
                        .as_object()
                        .unwrap()
                        .clone()
                })
                .collect(),
            held,
            json!({"mode":mode,"channel":crate::calculate::measure::channel(&grants),"host_limits":host_limits})
                .as_object()
                .unwrap()
                .clone(),
        )?;
        Ok(ProcessActivation {
            definition,
            pid,
            grants,
            settings: declaration.settings.clone(),
            room,
        })
    })();
    let activation = match result {
        Ok(value) => value,
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            let _ = pool.release(pid);
            let _ = book.discard(pid);
            let _ =
                std::fs::remove_file(options.root.join(".linope/secrets").join(pid.to_string()));
            return Err(error);
        }
    };
    let mut process = CapabilityProcess::new(child, input, frames, activation);
    if !process.activation.room.shell.env_file.is_empty() {
        process.secret_copy = Some(process.activation.room.shell.env_file.clone().into());
    }
    if let Err(error) = process.open_program() {
        let _ = process.stop();
        let _ = pool.release(pid);
        let _ = book.discard(pid);
        return Err(error);
    }
    if let Err(error) = book.note_os(pid, super::process_manager::liveness::process_identity(pid)) {
        let _ = process.stop();
        let _ = pool.release(pid);
        let _ = book.discard(pid);
        return Err(error);
    }
    Ok(process)
}
