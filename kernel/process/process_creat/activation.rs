use super::instances::CapabilityDefinition;
use crate::{
    Result,
    environment::KernelEnvironment,
    resource::{definition::ResourceGrant, handle_view::ResourceContext},
};
use serde_json::{Value, json};
#[derive(Clone)]
pub struct ProcessActivation {
    pub definition: CapabilityDefinition,
    pub pid: i64,
    pub grants: Vec<ResourceGrant>,
    pub settings: crate::Object,
    pub room: KernelEnvironment,
}
impl ProcessActivation {
    pub fn payload(&self) -> Result<Value> {
        let context = ResourceContext {
            pid: self.pid,
            capability_id: self.definition.instance_id.clone(),
            grants: self.grants.clone(),
            created_at: crate::resource::memory::runtime::now(),
            settings: self.settings.clone(),
        };
        Ok(
            json!({"pid":self.pid,"thread_id":self.pid.to_string(),"instance_id":self.definition.instance_id,"module_paths":self.definition.module_paths,"entrypoint":self.definition.entrypoint,"resource_context":context.payload(),"environment":self.room.shell,"room":self.room.payload()?,"host_policy":self.room.policy}),
        )
    }
}
