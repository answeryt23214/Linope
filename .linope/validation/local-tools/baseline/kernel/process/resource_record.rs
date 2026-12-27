use crate::{
    KernelError, Object, Result,
    resource::{definition::ResourceGrant, lease::ResourceLease},
};
use serde::{Deserialize, Serialize};
use std::{collections::BTreeMap, path::PathBuf};
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum RecordStatus {
    Opening,
    Ready,
    Closing,
    Closed,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HeldResource {
    pub lease_id: String,
    pub kind: String,
    pub resource_id: String,
    pub share_mode: String,
    pub fencing_token: u64,
    pub handle: String,
    pub identity: Object,
    #[serde(default)]
    pub alias: String,
    #[serde(default)]
    pub operations: Vec<String>,
    #[serde(default)]
    pub instance_id: String,
    #[serde(default)]
    pub generation: u64,
    #[serde(default)]
    pub policy_version: u64,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProcessResourceRecord {
    pub pid: i64,
    pub capability_id: String,
    pub status: RecordStatus,
    pub claims: Vec<Object>,
    pub leases: Vec<HeldResource>,
    pub room: Object,
    pub started: String,
    #[serde(default)]
    pub instance_id: String,
    #[serde(default)]
    pub generation: u64,
    #[serde(default)]
    pub kernel_epoch: String,
    #[serde(default)]
    pub historical: bool,
}
impl ProcessResourceRecord {
    pub fn grants(&self) -> Vec<ResourceGrant> {
        self.leases
            .iter()
            .map(|lease| ResourceGrant {
                resource_id: lease.resource_id.clone(),
                kind: lease.kind.clone(),
                handle: lease.handle.clone(),
                metadata: serde_json::json!({"identity":lease.identity})
                    .as_object()
                    .unwrap()
                    .clone(),
                alias: lease.alias.clone(),
                operations: lease.operations.clone(),
                instance_id: lease.instance_id.clone(),
                generation: lease.generation,
                policy_version: lease.policy_version,
                ..Default::default()
            })
            .collect()
    }
}
pub struct ProcessResourceBook {
    pub records: BTreeMap<i64, ProcessResourceRecord>,
    pub ledger: Option<PathBuf>,
}
impl ProcessResourceBook {
    pub fn new(ledger: Option<PathBuf>) -> Result<Self> {
        let records = if let Some(path) = &ledger {
            super::ledger::read(path)?
        } else {
            Vec::new()
        };
        Ok(Self {
            records: records.into_iter().map(|r| (r.pid, r)).collect(),
            ledger,
        })
    }
    pub fn open(&mut self, pid: i64, capability: &str) -> Result<()> {
        self.open_instance(pid, capability, "", "", 0)
    }
    pub(crate) fn open_instance(
        &mut self,
        pid: i64,
        capability: &str,
        epoch: &str,
        instance: &str,
        generation: u64,
    ) -> Result<()> {
        if pid <= 0 {
            return Err(KernelError::runtime(format!("Invalid pid: {pid}")));
        }
        if self
            .records
            .get(&pid)
            .is_some_and(|r| r.status != RecordStatus::Closed)
        {
            return Err(KernelError::runtime(format!(
                "This process already has a record: {pid}"
            )));
        }
        let previous = self.records.insert(
            pid,
            ProcessResourceRecord {
                pid,
                capability_id: capability.into(),
                status: RecordStatus::Opening,
                claims: Vec::new(),
                leases: Vec::new(),
                room: Object::new(),
                started: String::new(),
                instance_id: instance.into(),
                generation,
                kernel_epoch: epoch.into(),
                historical: epoch.is_empty(),
            },
        );
        if let Err(error) = self.save() {
            self.records.remove(&pid);
            if let Some(old) = previous {
                self.records.insert(pid, old);
            }
            return Err(error);
        }
        Ok(())
    }
    pub fn attach(
        &mut self,
        pid: i64,
        claims: Vec<Object>,
        leases: Vec<HeldResource>,
        room: Object,
    ) -> Result<()> {
        let record = self
            .records
            .get_mut(&pid)
            .filter(|r| r.status == RecordStatus::Opening)
            .ok_or_else(|| {
                KernelError::runtime(format!("This process has no open record: {pid}"))
            })?;
        record.claims = claims;
        record.leases = leases;
        record.room = room;
        record.status = RecordStatus::Ready;
        self.save()
    }
    pub fn note_os(&mut self, pid: i64, started: String) -> Result<()> {
        if let Some(record) = self.records.get_mut(&pid) {
            record.started = started;
        }
        self.save()
    }
    pub fn close(&mut self, pid: i64) -> Result<()> {
        if let Some(record) = self.records.get_mut(&pid) {
            record.status = RecordStatus::Closed;
        }
        self.save()
    }
    pub fn discard(&mut self, pid: i64) -> Result<()> {
        self.records.remove(&pid);
        self.save()
    }
    pub fn drop_handle(&mut self, pid: i64, handle: &str) -> Result<()> {
        if let Some(record) = self.records.get_mut(&pid) {
            record.leases.retain(|r| r.handle != handle);
        }
        self.save()
    }
    pub fn save(&self) -> Result<()> {
        if let Some(path) = &self.ledger {
            super::ledger::write(path, &self.records.values().cloned().collect::<Vec<_>>())?;
        }
        Ok(())
    }
}
pub fn held_from_grant(grant: &ResourceGrant, lease: &ResourceLease) -> HeldResource {
    HeldResource {
        lease_id: lease.lease_id.clone(),
        kind: grant.kind.clone(),
        resource_id: grant.resource_id.clone(),
        share_mode: if grant.share_mode == crate::resource::definition::ResourceShareMode::Shared {
            "shared"
        } else {
            "exclusive"
        }
        .into(),
        fencing_token: lease.fencing_token,
        handle: grant.handle.clone(),
        identity: grant.identity(),
        alias: grant.alias.clone(),
        operations: grant.operations.clone(),
        instance_id: grant.instance_id.clone(),
        generation: grant.generation,
        policy_version: grant.policy_version,
    }
}
