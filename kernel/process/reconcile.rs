//! Resource attachment and rollback are independent of process transport.
use crate::{
    KernelError, Result,
    environment::{HostExecutionPolicy, KernelEnvironment},
    process::{
        declaration::ProcessDeclaration,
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
/// Attach an already-owned native identity; any error rolls back the lease and record.
pub fn attach_resources(
    pool: &mut ResourcePool,
    book: &mut ProcessResourceBook,
    declaration: &ProcessDeclaration,
    pid: i64,
    room: &KernelEnvironment,
    shared: &[String],
) -> Result<()> {
    if book.records.get(&pid).is_some_and(|record| {
        record.status != crate::process::resource_record::RecordStatus::Closed
    }) || !pool.store.active_for(pid).is_empty()
    {
        return Err(KernelError::runtime(format!(
            "This process already owns resources: {pid}"
        )));
    }
    let result = (|| {
        book.open(pid, &declaration.capability)?;
        let compiled = compile_declaration(declaration, pid, shared, &pool.registry)?;
        let grants = pool.bind(pid, &declaration.capability, &compiled)?;
        let leases = pool.store.active_for(pid);
        let held = grants
            .iter()
            .map(|grant| {
                held_from_grant(
                    grant,
                    leases
                        .iter()
                        .find(|lease| lease.resource_id == grant.resource_id)
                        .unwrap(),
                )
            })
            .collect();
        book.attach(
            pid,
            compiled
                .iter()
                .map(|row| {
                    json!({"kind":row.kind,"identity":row.identity})
                        .as_object()
                        .unwrap()
                        .clone()
                })
                .collect(),
            held,
            json!({"mode":room.filesystem.access_mode})
                .as_object()
                .unwrap()
                .clone(),
        )?;
        book.note_os(
            pid,
            crate::process::process_manager::liveness::process_identity(pid),
        )?;
        Ok(())
    })();
    if result.is_err() {
        let _ = pool.release(pid);
        let _ = book.discard(pid);
    }
    result
}
pub fn disconnected() -> KernelError {
    KernelError::new("CapabilityNotConnected", "能力未连接")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::process::resource_record::RecordStatus;
    fn room(pid: i64, cwd: &Path) -> KernelEnvironment {
        KernelEnvironment::build(crate::environment::ProcessEnvironment::current(pid,"test",cwd).unwrap(),HostExecutionPolicy::default(),json!({"mode":"read-only","scope":"workspace","cwd":cwd,"roots":[cwd],"writable_roots":[],"temp_root":std::env::temp_dir()}),&[]).unwrap()
    }
    #[test]
    fn attachment_failure_rolls_back_only_its_new_record_and_leases() {
        let temp = crate::test_support::Temp::new();
        let mut pool = ResourcePool::default();
        let mut book = ProcessResourceBook::new(None).unwrap();
        let invalid: ProcessDeclaration = serde_json::from_value(
            json!({"capability":"bad","resources":[{"kind":"unknown","identity":{}}]}),
        )
        .unwrap();
        assert!(
            attach_resources(
                &mut pool,
                &mut book,
                &invalid,
                101,
                &room(101, &temp.0),
                &[]
            )
            .is_err()
        );
        assert!(!book.records.contains_key(&101));
        assert!(pool.store.active_for(101).is_empty());
        let valid: ProcessDeclaration = serde_json::from_value(
            json!({"capability":"test","resources":[{"kind":"tool","identity":{"id":"test"}}]}),
        )
        .unwrap();
        attach_resources(&mut pool, &mut book, &valid, 102, &room(102, &temp.0), &[]).unwrap();
        let handle = book.records[&102].leases[0].handle.clone();
        assert!(
            attach_resources(
                &mut pool,
                &mut book,
                &invalid,
                102,
                &room(102, &temp.0),
                &[]
            )
            .is_err()
        );
        assert_eq!(book.records[&102].status, RecordStatus::Ready);
        assert_eq!(book.records[&102].leases[0].handle, handle);
        assert_eq!(pool.store.active_for(102).len(), 1);
    }
}
