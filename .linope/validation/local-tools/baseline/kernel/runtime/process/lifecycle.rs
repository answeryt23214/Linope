//! Process registration, host launch, and stop. One runtime owns the tables.
use crate::runtime::KernelRuntime;
use crate::{
    KernelError, Object, Result,
    communication::identity::Identity,
    file_system::{mailbox, message::FileMessage},
    process::{
        declaration::from_params,
        instance::Instance,
        process_manager::launcher::{self, resolve_program},
        resource_record::held_from_grant,
    },
    resource::{
        compile::{InstanceStamp, bootstrap_compiled, compile_granted},
        definition::ResourceShareMode,
        policy::requested_ranges,
    },
};
use serde_json::{Value, json};
use std::path::Path;

impl KernelRuntime {
    pub(crate) fn list(&self, caller: &Identity) -> Result<Value> {
        let mut rows: Vec<_> = self
            .instances
            .values()
            .filter(|instance| match caller.role.as_str() {
                "model_tool" => {
                    !self.services.contains(&instance.instance_id)
                        && self.model_allows(caller, &instance.capability)
                }
                "admin" => true,
                _ => instance.instance_id == caller.instance_id,
            })
            .map(|instance| {
                json!({
                    "instance_id": instance.instance_id,
                    "pid": instance.pid,
                    "generation": instance.generation,
                    "capability": instance.capability,
                    "ready": instance.ready,
                    "service": self.services.contains(&instance.instance_id),
                })
            })
            .collect();
        rows.sort_by_key(|row| row["pid"].as_i64());
        Ok(json!(rows))
    }

    pub(crate) fn launch_process(&mut self, params: &Value) -> Result<Value> {
        if params.get("pid").is_some() {
            return Err(KernelError::value(
                "Logical PIDs are allocated by the kernel",
            ));
        }
        let command = params["command"]
            .as_array()
            .map(|items| {
                items
                    .iter()
                    .filter_map(|item| item.as_str().map(str::to_owned))
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();
        if self
            .policies
            .is_provider(params["capability"].as_str().unwrap_or(""))
        {
            return Err(KernelError::permission(
                "Provider must use verified package launch",
            ));
        }
        if params["authority"] == "admin" && !command.is_empty() {
            return Err(KernelError::permission(
                "Independent registration does not start a host program",
            ));
        }
        if command.is_empty() {
            self.launch_record(params)
        } else {
            let capability = params["capability"].as_str().unwrap_or("");
            let resources = params["resources"].clone();
            let install = self.install.clone();
            self.launch_host(&install, capability, &command, resources)
        }
    }

    pub fn launch_record(&mut self, params: &Value) -> Result<Value> {
        if params.get("pid").is_some() {
            return Err(KernelError::value(
                "Logical PIDs are allocated by the kernel",
            ));
        }
        let capability = params["capability"].as_str().unwrap_or("").to_string();
        if capability.is_empty() {
            return Err(KernelError::value("Missing capability"));
        }
        self.guard_plugin(&capability)?;
        // Only process.launch from the administrator can select an independent grant.
        // LP-based launches pass only the declaration's resources.
        let independent = params["authority"] == "admin";
        let bootstrap = self.policies.is_provider(&capability);
        if bootstrap && self.instances.values().any(|i| i.bootstrap) {
            return Err(KernelError::permission("Provider already active"));
        }
        let declaration = from_params(params, &capability)?;
        let pid = self.pids.allocate()?;
        let generation = pid as u64;
        let instance_id = format!("{}-{generation}", self.epoch);
        let stamp = InstanceStamp {
            instance_id: instance_id.clone(),
            generation,
            policy_version: if bootstrap || independent {
                0
            } else {
                self.policies.version
            },
        };
        self.book
            .open_instance(pid, &capability, &self.epoch, &instance_id, generation)?;
        let result = (|| {
            let compiled = if bootstrap {
                bootstrap_compiled(&capability, pid, &stamp)?
            } else {
                let requested = requested_ranges(&declaration);
                let granted = if independent {
                    self.policies.intersect(
                        &requested,
                        &self.pool.registry,
                        &self.policies.ceiling,
                    )?
                } else {
                    self.launch_grants(&capability, &requested)?
                };
                compile_granted(&declaration, pid, &granted, &stamp)?
            };
            if compiled.iter().any(|item| {
                item.kind == "file"
                    && item.share_mode == ResourceShareMode::Exclusive
                    && item
                        .identity
                        .get("root")
                        .and_then(|value| value.as_str())
                        .is_some_and(|root| self.pool.store.file_root_in_use(root))
            }) {
                return Err(KernelError::value(
                    "This directory is already mapped and must be shared explicitly",
                ));
            }
            let grants = self.pool.bind(pid, &capability, &compiled)?;
            let leases = self.pool.store.active_for(pid);
            let held = grants
                .iter()
                .map(|grant| {
                    held_from_grant(
                        grant,
                        leases
                            .iter()
                            .find(|lease| lease.resource_id == grant.resource_id)
                            .expect("lease"),
                    )
                })
                .collect();
            self.book.attach(
                pid,
                compiled
                    .iter()
                    .map(|row| {
                        json!({"kind": row.kind, "alias": row.alias, "operations": row.operations})
                            .as_object()
                            .cloned()
                            .unwrap_or_default()
                    })
                    .collect(),
                held,
                Object::new(),
            )?;
            Ok(())
        })();
        if let Err(error) = result {
            let _ = self.pool.release(pid);
            let _ = self.book.discard(pid);
            return Err(error);
        }
        if !bootstrap && !independent {
            self.reviews.claims.insert(instance_id.clone(), declaration);
        }
        let identity = Identity {
            connection_id: String::new(),
            role: "capability".into(),
            instance_id: instance_id.clone(),
            pid,
            generation,
            epoch: self.epoch.clone(),
        };
        let credential = self.issue_credential(identity);
        let command = params["command"]
            .as_array()
            .map(|items| {
                items
                    .iter()
                    .filter_map(|item| item.as_str().map(str::to_owned))
                    .collect()
            })
            .unwrap_or_default();
        self.instances.insert(
            instance_id.clone(),
            Instance {
                instance_id: instance_id.clone(),
                generation,
                pid,
                capability,
                os_identity: String::new(),
                ready: false,
                bootstrap,
                connection_id: String::new(),
                command,
            },
        );
        let view = self.view_for(pid, &instance_id);
        Ok(json!({
            "instance_id": instance_id,
            "pid": pid,
            "generation": generation,
            "credential": credential,
            "epoch": self.epoch,
            "view": view,
        }))
    }

    pub fn launch_host(
        &mut self,
        manifest_dir: &Path,
        capability: &str,
        command: &[String],
        resources: Value,
    ) -> Result<Value> {
        if command.is_empty() {
            return Err(KernelError::value("The launch command is empty"));
        }
        let program = resolve_program(&command[0], manifest_dir)?;
        let mut argv = vec![program.to_string_lossy().into_owned()];
        argv.extend(command.iter().skip(1).cloned());
        let prepared = self.launch_record(&json!({
            "capability": capability,
            "command": argv,
            "resources": resources,
        }))?;
        let credential = prepared["credential"].as_str().unwrap_or("").to_string();
        let instance_id = prepared["instance_id"].as_str().unwrap().to_string();
        let boot = match mailbox::write_boot(&self.fs_root, &self.epoch, &credential, &self.fs_root)
        {
            Ok(path) => path,
            Err(error) => {
                let _ = self.stop(&self.administrator(), &json!({"instance_id": instance_id}));
                return Err(error);
            }
        };
        match launcher::spawn(manifest_dir, &argv, &boot) {
            Ok(spawned) => {
                if let Some(instance) = self.instances.get_mut(&instance_id) {
                    instance.os_identity = spawned.os_identity;
                }
                self.children.insert(instance_id.clone(), spawned.child);
                if let Some(stderr) = spawned.stderr {
                    self.plugin_io.insert(
                        instance_id.clone(),
                        crate::runtime::process::capture::start(stderr),
                    );
                }
                self.note_diagnostic(
                    "info",
                    "kernel",
                    "process.spawned",
                    json!({
                        "instance_id": instance_id,
                        "capability": capability,
                    }),
                );
                Ok(prepared)
            }
            Err(error) => {
                let _ = self.stop(&self.administrator(), &json!({"instance_id": instance_id}));
                Err(error)
            }
        }
    }

    pub fn stop_external(&mut self, caller: &Identity, params: &Value) -> Result<Value> {
        let instance_id = params["instance_id"].as_str().unwrap_or("").to_string();
        let Some(instance) = self.instances.get(&instance_id).cloned() else {
            return Err(KernelError::new("LookupError", "No such process instance"));
        };
        if caller.role != "admin" && caller.instance_id != instance_id {
            self.require_target(caller, "stop", &instance_id)?;
        }
        if self.book.records.get(&instance.pid).is_some_and(|record| {
            record.status == crate::process::resource_record::RecordStatus::Closed
        }) {
            return Err(KernelError::permission(
                "A closed process cannot be stopped",
            ));
        }
        let activity = crate::trace::activity::ActivityLog {
            path: self.workspace.join(".linope/activity.jsonl"),
        }
        .latest(instance.pid)
        .ok()
        .flatten()
        .and_then(|row| {
            row.get("activity")
                .and_then(Value::as_str)
                .map(str::to_owned)
        })
        .unwrap_or_default();
        if !activity.is_empty() && activity != "sleeping" {
            return Err(KernelError::permission(
                "A working process cannot be stopped from this page",
            ));
        }
        let started = params["started"].as_str().unwrap_or("");
        let expected = self
            .book
            .records
            .get(&instance.pid)
            .map(|record| record.started.as_str())
            .unwrap_or("");
        if !expected.is_empty() && started != expected {
            return Err(KernelError::permission(
                "The start mark on this page is no longer valid",
            ));
        }
        self.stop(caller, params)
    }

    pub fn stop(&mut self, caller: &Identity, params: &Value) -> Result<Value> {
        let instance_id = params["instance_id"].as_str().unwrap_or("").to_string();
        if caller.role != "admin" && caller.instance_id != instance_id {
            self.require_target(caller, "stop", &instance_id)?;
        }
        let Some(instance) = self.instances.get(&instance_id).cloned() else {
            return Err(KernelError::new("LookupError", "No such process instance"));
        };
        self.drain_plugin_io(&instance_id);
        let mut exit_code = None;
        if let Some(mut child) = self.children.remove(&instance_id) {
            if let Ok(Some(status)) = child.try_wait() {
                exit_code = status.code();
                let _ = crate::process::process_manager::lifecycle::finish(child);
            } else {
                if let Ok(status) = crate::process::process_manager::lifecycle::finish(child) {
                    exit_code = status.code();
                }
            }
        }
        self.drain_plugin_io(&instance_id);
        self.plugin_io.remove(&instance_id);
        self.note_diagnostic(
            "info",
            "kernel",
            "process.exited",
            json!({
                "instance_id": instance_id,
                "pid": instance.pid,
                "capability": instance.capability,
                "exit_code": exit_code,
                "ready": instance.ready,
            }),
        );
        self.disconnect_instance(&instance)?;
        let prefix = format!("{}_", instance.instance_id);
        self.reviews
            .submissions
            .retain(|k, _| !k.starts_with(&prefix));
        self.pool.release(instance.pid)?;
        if instance.ready {
            self.book.close(instance.pid)?;
        } else {
            self.book.discard(instance.pid)?;
        }
        if !instance.connection_id.is_empty() {
            let session = mailbox::runtime_dir(&self.fs_root, &self.epoch)
                .join("sessions")
                .join(mailbox::safe_key(&instance.connection_id));
            let _ = std::fs::remove_dir_all(session);
        }
        self.instances.remove(&instance_id);
        self.sessions.publish(
            "process.closed",
            &instance_id,
            Some(instance.pid),
            json!({"capability": instance.capability}),
        );
        Ok(json!({"stopped": instance_id}))
    }
}

impl KernelRuntime {
    pub(crate) fn disconnect_instance(&mut self, instance: &Instance) -> Result<()> {
        let id = &instance.instance_id;
        if instance.bootstrap {
            self.suspend_provider()?;
        }
        self.reviews.claims.remove(id);
        self.groups.remove(id);
        self.terminals.retain(|_, owner| owner != id);
        self.config.remove(id);
        self.services.remove(id);
        self.sessions.sessions.remove(&instance.connection_id);
        self.sessions.questions.retain(|_, q| q.instance_id != *id);
        self.managed.remove(id);
        self.tool_instances.retain(|_, key| key != id);
        self.credentials.retain(|token, c| {
            if c.instance_id != *id {
                return true;
            }
            let _ = std::fs::remove_file(mailbox::boot_path(&self.fs_root, &self.epoch, token));
            false
        });
        let failed: Vec<_> = self
            .broker
            .inflight
            .values()
            .filter(|j| j.target_instance == *id)
            .map(|j| j.child_request_id.clone())
            .collect();
        for key in failed {
            self.finish_inflight(
                &key,
                &FileMessage::failure(None, -32000, "Capability exited"),
            )?;
        }
        self.tasks.remove(&instance.pid);
        Ok(())
    }
}
