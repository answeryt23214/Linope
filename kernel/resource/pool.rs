use super::{
    compile::CompiledResource,
    definition::ResourceGrant,
    handle_view::ResourceContext,
    lease::{HandleRevocation, ResourceEntity, ResourceLeaseManager, random_hex},
    resource_contract::ResourceRegistry,
};
use crate::{KernelError, Object, Result};
use serde_json::json;
use std::collections::BTreeMap;

#[derive(Default)]
pub struct ResourcePool {
    pub store: ResourceLeaseManager,
    pub registry: ResourceRegistry,
    grants: BTreeMap<i64, Vec<ResourceGrant>>,
    events: Vec<serde_json::Value>,
}
impl ResourcePool {
    pub fn configured(home: &std::path::Path) -> Result<Self> {
        let mut pool = Self::default();
        pool.store.memory = super::memory::runtime::MemoryRuntime::configured(home)?;
        Ok(pool)
    }
    pub fn bind(
        &mut self,
        pid: i64,
        capability: &str,
        compiled: &[CompiledResource],
    ) -> Result<Vec<ResourceGrant>> {
        let grants: Vec<_> = compiled
            .iter()
            .map(|item| ResourceGrant {
                resource_id: item.resource_id.clone(),
                kind: item.kind.clone(),
                handle: random_hex(16),
                metadata: json!({"identity":item.identity,"share_granted":item.share_granted})
                    .as_object()
                    .unwrap()
                    .clone(),
                call_params: item.call_params.clone(),
                share_mode: item.share_mode,
            })
            .collect();
        let context = ResourceContext {
            pid,
            capability_id: capability.into(),
            grants: grants.clone(),
            created_at: super::memory::runtime::now(),
            settings: Object::new(),
        };
        self.store.acquire(&context)?;
        self.grants.insert(pid, grants.clone());
        for entity in self.store.take_pending_loads(pid) {
            match self.registry.open_entity(&entity.kind, &entity.identity) {
                Ok(state) => {
                    self.store.mark_loaded(&entity.resource_id, state);
                    self.events.push(json!({"event":"resource_load_succeeded","pid":pid,"resource_id":entity.resource_id,"kind":entity.kind,"handle":grants.iter().find(|grant| grant.resource_id == entity.resource_id).unwrap().handle}));
                }
                Err(error) => {
                    self.events.push(json!({"event":"resource_load_failed","pid":pid,"resource_id":entity.resource_id,"error":error.message}));
                    self.release(pid)?;
                    return Err(error);
                }
            }
        }
        Ok(grants)
    }
    pub fn grants_for(&self, pid: i64) -> Result<&[ResourceGrant]> {
        self.grants
            .get(&pid)
            .map(Vec::as_slice)
            .ok_or_else(|| KernelError::new("KeyError", pid.to_string()))
    }
    pub fn all_grants(&self) -> &BTreeMap<i64, Vec<ResourceGrant>> {
        &self.grants
    }
    pub fn release(&mut self, pid: i64) -> Result<Vec<ResourceEntity>> {
        let unloaded = self.store.release(pid);
        self.unload_all(&unloaded)?;
        Ok(unloaded)
    }
    pub fn authorize(&self, handle: &str, pid: i64) -> Result<()> {
        self.store.authorize(handle, pid)
    }
    pub fn revoke(&mut self, handle: &str) -> Result<HandleRevocation> {
        let revoked = self.store.revoke(handle)?;
        self.unload_all(&revoked.unloaded)?;
        self.events.push(json!({"event":"handle_revoked","handle":handle,"pid":revoked.pid,"resource_id":revoked.resource_id}));
        Ok(revoked)
    }
    pub fn take_events(&mut self) -> Vec<serde_json::Value> {
        std::mem::take(&mut self.events)
    }
    fn unload_all(&mut self, unloaded: &[ResourceEntity]) -> Result<()> {
        for entity in unloaded {
            self.registry
                .close_entity(&entity.kind, &entity.identity, entity.state.as_ref())?;
            self.store.mark_unloaded(&entity.resource_id)?;
            self.events
                .push(json!({"event":"resource_unloaded","resource_id":entity.resource_id}));
        }
        Ok(())
    }
}
