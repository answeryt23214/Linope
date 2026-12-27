use super::{
    compile::CompiledResource,
    definition::{ResourceGrant, ResourceShareMode},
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
        for item in compiled {
            if item.kind == "file" && item.share_mode == ResourceShareMode::Exclusive {
                let root = item
                    .identity
                    .get("root")
                    .and_then(|value| value.as_str())
                    .unwrap_or("");
                if !root.is_empty() && self.store.file_root_in_use(root) {
                    return Err(KernelError::value(
                        "This directory is already mapped and must be shared explicitly",
                    ));
                }
            }
        }
        let grants: Vec<_> = compiled
            .iter()
            .map(|item| ResourceGrant {
                bound_targets: Default::default(),
                resource_id: item.resource_id.clone(),
                kind: item.kind.clone(),
                alias: item.alias.clone(),
                handle: random_hex(16),
                metadata: json!({"identity":item.identity,"share_granted":item.share_granted})
                    .as_object()
                    .unwrap()
                    .clone(),
                call_params: item.call_params.clone(),
                share_mode: item.share_mode,
                operations: item.operations.clone(),
                constraints: item.constraints.clone(),
                policy_version: item.policy_version,
                instance_id: item.instance_id.clone(),
                generation: item.generation,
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
        let existing = self.grants.contains_key(&pid);
        self.grants
            .entry(pid)
            .or_default()
            .extend(grants.iter().cloned());
        for entity in self.store.take_pending_loads(pid) {
            match self.registry.open_entity(&entity.kind, &entity.identity) {
                Ok(state) => {
                    self.store.mark_loaded(&entity.resource_id, state);
                    self.events.push(json!({"event":"resource_load_succeeded","pid":pid,"resource_id":entity.resource_id,"kind":entity.kind,"handle":grants.iter().find(|grant| grant.resource_id == entity.resource_id).unwrap().handle}));
                }
                Err(error) => {
                    self.events.push(json!({"event":"resource_load_failed","pid":pid,"resource_id":entity.resource_id,"error":error.message}));
                    for grant in &grants {
                        self.revoke(&grant.handle)?;
                    }
                    if !existing {
                        self.grants.remove(&pid);
                    }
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
        self.grants.remove(&pid);
        self.unload_all(&unloaded)?;
        Ok(unloaded)
    }
    pub fn authorize(&self, handle: &str, pid: i64) -> Result<()> {
        self.store.authorize(handle, pid)
    }
    pub(crate) fn bind_tool(&mut self, pid: i64, handle: &str, instance: &str) -> Result<()> {
        self.authorize(handle, pid)?;
        let slot = self
            .grants
            .get_mut(&pid)
            .and_then(|rows| {
                rows.iter_mut()
                    .find(|g| g.handle == handle && g.kind == "tool" && g.allows("call"))
            })
            .ok_or_else(|| KernelError::permission("Invalid tool lease"))?;
        slot.bound_targets.insert(instance.into());
        Ok(())
    }
    pub(crate) fn forget_target(&mut self, instance: &str) {
        for grant in self.grants.values_mut().flatten() {
            grant.bound_targets.remove(instance);
        }
    }
    pub fn suspend(&mut self, pid: i64) -> Result<()> {
        let pending: Vec<_> = self
            .grants_for(pid)?
            .iter()
            .filter(|g| g.policy_version != 0)
            .map(|g| g.handle.clone())
            .collect();
        for handle in pending {
            self.revoke(&handle)?;
        }
        Ok(())
    }
    pub fn revoke(&mut self, handle: &str) -> Result<HandleRevocation> {
        let revoked = self.store.revoke(handle)?;
        if let Some(grants) = self.grants.get_mut(&revoked.pid) {
            grants.retain(|grant| grant.handle != handle);
        }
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
