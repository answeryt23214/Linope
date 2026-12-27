use super::{
    definition::ResourceShareMode, handle_view::ResourceContext, memory::runtime::MemoryRuntime,
};
use crate::{KernelError, Object, Result};
use rand::{RngCore, rngs::OsRng};
use std::collections::BTreeMap;

#[derive(Debug, Clone)]
pub struct ResourceLease {
    pub lease_id: String,
    pub pid: i64,
    pub resource_id: String,
    pub fencing_token: u64,
    pub share_mode: ResourceShareMode,
}
#[derive(Debug, Clone)]
pub struct ResourceEntity {
    pub resource_id: String,
    pub kind: String,
    pub identity: Object,
    pub status: String,
    pub refcount: usize,
    pub fencing_token: u64,
    pub state: Option<Object>,
}
#[derive(Debug, Clone)]
pub struct HandleRevocation {
    pub handle: String,
    pub pid: i64,
    pub resource_id: String,
    pub unloaded: Vec<ResourceEntity>,
}
#[derive(Clone, PartialEq, Eq)]
enum HandleStatus {
    Active,
    Revoked,
    Released,
}
struct Handle {
    pid: i64,
    resource_id: String,
    fencing_token: u64,
    status: HandleStatus,
    instance_id: String,
    generation: u64,
    policy_version: u64,
    operations: Vec<String>,
    alias: String,
}
#[derive(Debug, Clone)]
pub struct LiveHandle {
    pub pid: i64,
    pub resource_id: String,
    pub fencing_token: u64,
    pub instance_id: String,
    pub generation: u64,
    pub policy_version: u64,
    pub operations: Vec<String>,
    pub alias: String,
}
#[derive(Default)]
pub struct ResourceLeaseManager {
    leases: Vec<ResourceLease>,
    entities: BTreeMap<String, ResourceEntity>,
    handles: BTreeMap<String, Handle>,
    pending_loads: BTreeMap<i64, Vec<String>>,
    pub memory: MemoryRuntime,
}
pub fn random_hex(bytes: usize) -> String {
    let mut buffer = vec![0u8; bytes];
    OsRng.fill_bytes(&mut buffer);
    buffer.iter().map(|byte| format!("{byte:02x}")).collect()
}
pub fn next_fencing_token(
    mode: ResourceShareMode,
    active: &[ResourceShareMode],
    current: u64,
) -> Result<u64> {
    if mode == ResourceShareMode::Exclusive {
        if !active.is_empty() {
            return Err(KernelError::runtime("Resource is already leased"));
        }
        Ok(current + 1)
    } else if active.contains(&ResourceShareMode::Exclusive) {
        Err(KernelError::runtime(
            "Resource is already leased exclusively",
        ))
    } else {
        Ok(current)
    }
}
impl ResourceLeaseManager {
    pub fn authorize(&self, handle: &str, pid: i64) -> Result<()> {
        let record = self
            .handles
            .get(handle)
            .filter(|record| record.status == HandleStatus::Active)
            .ok_or_else(|| KernelError::permission("Old credential can no longer write"))?;
        if record.pid != pid {
            return Err(KernelError::permission(
                "This handle does not belong to this process",
            ));
        }
        if self.entities[&record.resource_id].fencing_token != record.fencing_token {
            return Err(KernelError::permission(
                "Old credential can no longer write",
            ));
        }
        Ok(())
    }
    pub fn inspect(&self, handle: &str) -> Result<LiveHandle> {
        let record = self
            .handles
            .get(handle)
            .filter(|record| record.status == HandleStatus::Active)
            .ok_or_else(|| KernelError::permission("Old credential can no longer write"))?;
        if self.entities[&record.resource_id].fencing_token != record.fencing_token {
            return Err(KernelError::permission(
                "Old credential can no longer write",
            ));
        }
        Ok(LiveHandle {
            pid: record.pid,
            resource_id: record.resource_id.clone(),
            fencing_token: record.fencing_token,
            instance_id: record.instance_id.clone(),
            generation: record.generation,
            policy_version: record.policy_version,
            operations: record.operations.clone(),
            alias: record.alias.clone(),
        })
    }
    pub fn file_root_in_use(&self, root: &str) -> bool {
        self.entities.values().any(|entity| {
            entity.kind == "file"
                && entity.refcount > 0
                && entity.identity.get("root").and_then(|value| value.as_str()) == Some(root)
        })
    }
    pub fn acquire(&mut self, context: &ResourceContext) -> Result<Vec<ResourceLease>> {
        let mut acquired = Vec::new();
        let mut pending = Vec::new();
        for grant in &context.grants {
            let entity = self
                .entities
                .entry(grant.resource_id.clone())
                .or_insert_with(|| ResourceEntity {
                    resource_id: grant.resource_id.clone(),
                    kind: grant.kind.clone(),
                    identity: grant.identity(),
                    status: "unloaded".into(),
                    refcount: 0,
                    fencing_token: 0,
                    state: None,
                });
            let active: Vec<_> = self
                .leases
                .iter()
                .filter(|lease| lease.resource_id == grant.resource_id)
                .map(|lease| lease.share_mode)
                .collect();
            let token = match next_fencing_token(grant.share_mode, &active, entity.fencing_token) {
                Ok(token) => token,
                Err(error) => {
                    for issued in &context.grants[..acquired.len()] {
                        self.revoke(&issued.handle)?;
                    }
                    return Err(error);
                }
            };
            if grant.share_mode == ResourceShareMode::Exclusive {
                entity.fencing_token = token;
            }
            if entity.refcount == 0 && entity.status != "loaded" {
                pending.push(grant.resource_id.clone());
            }
            entity.refcount += 1;
            let lease = ResourceLease {
                lease_id: random_hex(16),
                pid: context.pid,
                resource_id: grant.resource_id.clone(),
                fencing_token: token,
                share_mode: grant.share_mode,
            };
            self.handles.insert(
                grant.handle.clone(),
                Handle {
                    pid: context.pid,
                    resource_id: grant.resource_id.clone(),
                    fencing_token: token,
                    status: HandleStatus::Active,
                    instance_id: grant.instance_id.clone(),
                    generation: grant.generation,
                    policy_version: grant.policy_version,
                    operations: grant.operations.clone(),
                    alias: grant.alias.clone(),
                },
            );
            self.leases.push(lease.clone());
            acquired.push(lease);
        }
        self.pending_loads.insert(context.pid, pending);
        Ok(acquired)
    }
    pub fn take_pending_loads(&mut self, pid: i64) -> Vec<ResourceEntity> {
        self.pending_loads
            .remove(&pid)
            .unwrap_or_default()
            .iter()
            .map(|id| self.entities[id].clone())
            .collect()
    }
    pub fn mark_loaded(&mut self, id: &str, state: Object) {
        if let Some(entity) = self.entities.get_mut(id) {
            entity.status = "loaded".into();
            entity.state = Some(state);
        }
    }
    pub fn mark_unloaded(&mut self, id: &str) -> Result<()> {
        if let Some(entity) = self.entities.get_mut(id) {
            entity.status = "unloaded".into();
            entity.state = None;
        }
        self.memory.release_resource(id)
    }
    pub fn entity(&self, id: &str) -> Option<&ResourceEntity> {
        self.entities.get(id)
    }
    pub fn release(&mut self, pid: i64) -> Vec<ResourceEntity> {
        let unloaded = self.release_matching(pid, None);
        for record in self
            .handles
            .values_mut()
            .filter(|record| record.pid == pid && record.status == HandleStatus::Active)
        {
            record.status = HandleStatus::Released;
        }
        self.pending_loads.remove(&pid);
        unloaded
    }
    pub fn revoke(&mut self, handle: &str) -> Result<HandleRevocation> {
        let record = self
            .handles
            .get_mut(handle)
            .filter(|record| record.status == HandleStatus::Active)
            .ok_or_else(|| KernelError::new("KeyError", handle))?;
        record.status = HandleStatus::Revoked;
        let (pid, id) = (record.pid, record.resource_id.clone());
        Ok(HandleRevocation {
            handle: handle.into(),
            pid,
            unloaded: self.release_matching(pid, Some(&id)),
            resource_id: id,
        })
    }
    pub fn active_for(&self, pid: i64) -> Vec<ResourceLease> {
        self.leases
            .iter()
            .filter(|lease| lease.pid == pid)
            .cloned()
            .collect()
    }
    fn release_matching(&mut self, pid: i64, id: Option<&str>) -> Vec<ResourceEntity> {
        let mut unloaded = Vec::new();
        self.leases.retain(|lease| {
            if lease.pid != pid || id.is_some_and(|id| id != lease.resource_id) {
                return true;
            }
            let entity = self.entities.get_mut(&lease.resource_id).unwrap();
            entity.refcount = entity.refcount.saturating_sub(1);
            if entity.refcount == 0 && entity.status == "loaded" {
                unloaded.push(entity.clone());
            }
            false
        });
        unloaded
    }
}
