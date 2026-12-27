use super::instances::CapabilityDefinition;
use crate::{environment::KernelEnvironment, resource::definition::ResourceGrant};
#[derive(Clone)]
pub struct ProcessActivation {
    pub definition: CapabilityDefinition,
    pub pid: i64,
    pub grants: Vec<ResourceGrant>,
    pub settings: crate::Object,
    pub room: KernelEnvironment,
}
