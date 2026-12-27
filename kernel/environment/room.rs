use super::{
    filesystem::FilesystemView, identity::IdentityDoor, policy::HostExecutionPolicy,
    shell::ProcessEnvironment,
};
use crate::Result;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct KernelEnvironment {
    pub shell: ProcessEnvironment,
    pub policy: HostExecutionPolicy,
    pub filesystem: FilesystemView,
    pub identity: IdentityDoor,
    pub compute: Value,
    pub lifecycle: Value,
}
impl KernelEnvironment {
    pub fn build(
        shell: ProcessEnvironment,
        policy: HostExecutionPolicy,
        sandbox: Value,
        packages: &[String],
    ) -> Result<Self> {
        policy.validate()?;
        let filesystem = FilesystemView::from_policy(sandbox, packages, shell.pid)?;
        let identity = IdentityDoor {
            pid: shell.pid,
            capability_id: shell.capability_id.clone(),
            access_mode: filesystem.access_mode.clone(),
            secret_file: shell.env_file.clone(),
            secret_names: shell.env_file_keys.clone(),
        };
        let lifecycle = serde_json::to_value(&policy)?;
        Ok(Self {
            shell,
            policy,
            filesystem,
            identity,
            compute: json!({"max_concurrent_tasks":1,"max_sync_workers":1,"max_command_seconds":null,"confine":true}),
            lifecycle,
        })
    }
    pub fn payload(&self) -> Result<Value> {
        Ok(serde_json::to_value(self)?)
    }
}
