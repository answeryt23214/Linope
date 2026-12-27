//! Commit sealed contexts and recover ones left pending by a previous process.
use super::{
    context::{self, SealedContext, StoredRecord},
    gateway,
    git_store::GitStore,
    index::ContextIndex,
    mailbox,
};
use crate::Result;
use std::path::Path;

pub struct Archived {
    pub instance_id: String,
    pub request_id: String,
    pub pid: i64,
    pub task_id: String,
    pub status: String,
    pub archive: String,
}

pub fn commit_jobs(
    git: &GitStore,
    index: &mut ContextIndex,
    jobs: Vec<SealedContext>,
) -> Result<Vec<Archived>> {
    let mut updates = Vec::new();
    for job in jobs {
        let archive = match git.commit_sealed(&job) {
            Ok(commit) => commit,
            Err(_) => "failed".into(),
        };
        if let Some(record) = index
            .requests
            .iter_mut()
            .find(|item| item.instance_id == job.instance_id && item.request_id == job.request_id)
        {
            record.archive = archive.clone();
        }
        updates.push(Archived {
            instance_id: job.instance_id.clone(),
            request_id: job.request_id.clone(),
            pid: job.pid,
            task_id: job.task_ids.first().cloned().unwrap_or_default(),
            status: job.status.clone(),
            archive,
        });
    }
    Ok(updates)
}

pub fn recover(git: &GitStore, index: &mut ContextIndex, root: &Path) -> Result<()> {
    let pending: Vec<_> = index
        .requests
        .iter()
        .filter(|item| item.archive == "pending" || item.archive == "failed")
        .cloned()
        .collect();
    for item in pending {
        if let Some(commit) = git.find_commit(&item.instance_id, &item.request_id)? {
            if let Some(record) = index.requests.iter_mut().find(|row| {
                row.instance_id == item.instance_id && row.request_id == item.request_id
            }) {
                record.archive = commit;
            }
            continue;
        }
        let manifest =
            mailbox::live_dir(root, &item.instance_id, &item.request_id).join("manifest.json");
        if !manifest.is_file() {
            continue;
        }
        let sealed: SealedContext = serde_json::from_str(&std::fs::read_to_string(manifest)?)
            .unwrap_or_else(|_| {
                SealedContext::from_execution(
                    &gateway::execution_for(
                        item.pid,
                        &item.instance_id,
                        item.task_ids.first().map(String::as_str).unwrap_or(""),
                        &item.request_id,
                        &item.kernel_epoch,
                        item.caller.clone(),
                    ),
                    serde_json::Value::Null,
                )
            });
        let archive = git
            .commit_sealed(&sealed)
            .unwrap_or_else(|_| "failed".into());
        if let Some(record) = index
            .requests
            .iter_mut()
            .find(|row| row.instance_id == item.instance_id && row.request_id == item.request_id)
        {
            record.archive = archive;
        }
    }
    index.save()?;
    recover_records(git, index, root)?;
    Ok(())
}

/// Finish commits that were left pending. This never re-runs the recorded action.
pub fn recover_records(git: &GitStore, index: &mut ContextIndex, root: &Path) -> Result<()> {
    for mut record in context::pending_records(root)? {
        if let Some(commit) = git.find_record(&record.id)? {
            stamp_committed(&mut record, &commit);
        } else {
            match git.commit_record(root, &record) {
                Ok(commit) => stamp_committed(&mut record, &commit),
                Err(_) => {
                    record.status = "pending".into();
                    let _ = context::write_stored(root, &record);
                    continue;
                }
            }
        }
        context::write_stored(root, &record)?;
        index.note_message(&record);
    }
    if !index.messages.is_empty() {
        index.save()?;
    }
    Ok(())
}

fn stamp_committed(record: &mut StoredRecord, commit: &str) {
    record.status = "committed".into();
    record.revision = commit.into();
    record.message.revision = commit.into();
    if let Some(producer) = record.message.producer.as_mut() {
        producer.revision = commit.into();
    }
    record.producer.revision = commit.into();
}
