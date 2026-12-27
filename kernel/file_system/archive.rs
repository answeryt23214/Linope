//! One bounded writer publishes local records, saves the index and commits Git off the runtime thread.
//! The on-disk records and manifests are the retry queue, including on restart.
use super::{
    context::{self, StoredRecord},
    git_store::GitStore,
    index::{ContextIndex, IndexedRequest},
    paths::records_dir,
};
use crate::{KernelError, Result, file_system::message::payload_bytes};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    sync::mpsc::{self, Receiver, SyncSender},
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

const LIMIT: usize = 128;

pub(crate) use super::git_store::Job;

type Revisions = BTreeMap<String, String>;

fn commit_jobs(git: &GitStore, root: &Path, jobs: &[Job], check: bool) -> Result<Revisions> {
    git.initialize()?;
    let mut revisions = if check {
        git.committed(jobs)?
    } else {
        Revisions::new()
    };
    let fresh: Vec<_> = jobs
        .iter()
        .filter(|job| !revisions.contains_key(&job.key()))
        .collect();
    if !fresh.is_empty() {
        let revision = git.commit(root, &fresh)?;
        for job in fresh {
            revisions.insert(job.key(), revision.clone());
        }
    }
    for job in jobs {
        if let Job::Record { id, relative } = job {
            let mut record = context::read_stored(&records_dir(root).join(relative))?;
            if record.id != *id || record.relative != *relative {
                return Err(KernelError::value("Archive record identity mismatch"));
            }
            stamp_committed(&mut record, &revisions[&job.key()]);
            context::write_stored(root, &record)?;
        }
    }
    Ok(revisions)
}

pub(crate) struct Worker {
    send: Option<SyncSender<Work>>,
    done: Receiver<Update>,
    thread: Option<JoinHandle<()>>,
    queued: context::PendingWrites,
    initial: Option<ContextIndex>,
    bytes: usize,
    busy: bool,
    dirty: bool,
    check: bool,
    retry: Option<Instant>,
    delay: Duration,
}
struct Work {
    writes: context::PendingWrites,
    initial: Option<ContextIndex>,
    commit: bool,
    check: bool,
}
pub(crate) struct Update {
    pub local: ContextIndex,
    pub published: Result<()>,
    pub revisions: Result<Vec<(Job, String)>>,
    more: bool,
    committed: bool,
}
fn window(index: &ContextIndex) -> Vec<Job> {
    let records = index
        .messages
        .iter()
        .filter(|r| pending(&r.status))
        .take(LIMIT)
        .map(|r| {
            (
                r.order,
                Job::Record {
                    id: r.id.clone(),
                    relative: r.relative.clone(),
                },
            )
        });
    let requests = index
        .requests
        .iter()
        .filter(|r| pending(&r.archive))
        .take(LIMIT)
        .map(|r| {
            (
                r.order,
                Job::Request {
                    epoch: r.kernel_epoch.clone(),
                    instance: r.instance_id.clone(),
                    request: r.request_id.clone(),
                },
            )
        });
    let mut jobs: Vec<_> = records.chain(requests).collect();
    jobs.sort_by_key(|(order, _)| *order);
    jobs.into_iter().take(LIMIT).map(|(_, j)| j).collect()
}
pub(crate) fn apply(index: &mut ContextIndex, updates: &[(Job, String)]) {
    for (job, rev) in updates {
        match job {
            Job::Record { id, .. } => {
                if let Some(row) = index.messages.iter_mut().find(|r| &r.id == id) {
                    row.revision = rev.clone();
                    row.status = "committed".into();
                }
            }
            Job::Request {
                epoch,
                instance,
                request,
            } => {
                if let Some(row) = index.requests.iter_mut().find(|r| {
                    &r.kernel_epoch == epoch
                        && &r.instance_id == instance
                        && &r.request_id == request
                }) {
                    row.archive = rev.clone();
                }
            }
        }
    }
}
fn run(root: &Path, git: &GitStore, index: &mut ContextIndex, mut work: Work) -> Update {
    if let Some(initial) = work.initial {
        *index = initial;
    }
    let mut local = ContextIndex::default();
    let mut published = (|| {
        if work.writes.records.is_empty() && work.writes.requests.is_empty() {
            return Ok(());
        }
        context::publish(root, &mut work.writes)?;
        for record in &work.writes.records {
            local.note_message(record);
            index.note_message(record);
        }
        for sealed in &work.writes.requests {
            let row = IndexedRequest::from_sealed(sealed, "pending");
            index.upsert(row.clone());
            local.requests.push(row);
        }
        index.save()
    })();
    drop(work.writes);
    let revisions = (|| {
        if !work.commit {
            return Ok(vec![]);
        }
        let jobs = window(index);
        if jobs.is_empty() {
            return Ok(vec![]);
        }
        let mut revisions = commit_jobs(git, root, &jobs, work.check)?;
        let updates: Vec<_> = jobs
            .into_iter()
            .map(|job| {
                let revision = revisions.remove(&job.key()).unwrap();
                (job, revision)
            })
            .collect();
        apply(index, &updates);
        if let Err(error) = index.save() {
            published = Err(error);
        }
        Ok(updates)
    })();
    Update {
        local,
        published,
        revisions,
        more: backlog(index) > 0,
        committed: work.commit,
    }
}
impl Worker {
    pub fn start(root: PathBuf, git: GitStore) -> Result<Self> {
        let (send, work) = mpsc::sync_channel(1);
        let (finish, done) = mpsc::sync_channel(1);
        let thread = thread::Builder::new()
            .name("context-archive".into())
            .spawn(move || {
                let mut index = ContextIndex {
                    path: super::paths::index_path(&root),
                    ..Default::default()
                };
                while let Ok(batch) = work.recv() {
                    if finish.send(run(&root, &git, &mut index, batch)).is_err() {
                        break;
                    }
                }
            })?;
        Ok(Self {
            send: Some(send),
            done,
            thread: Some(thread),
            queued: Default::default(),
            initial: None,
            bytes: 0,
            busy: false,
            dirty: false,
            check: false,
            retry: None,
            delay: Duration::from_millis(100),
        })
    }
    fn reserve(&mut self, bytes: usize) -> Result<()> {
        if self.bytes.saturating_add(bytes) > 32 * 1024 * 1024
            || self.queued.records.len() + self.queued.requests.len() >= 512
        {
            return Err(KernelError::runtime("Archive queue full"));
        }
        self.bytes += bytes;
        Ok(())
    }
    pub fn record(&mut self, record: StoredRecord) -> Result<()> {
        self.reserve(
            payload_bytes(&record.message.params)
                + record.message.result.as_ref().map_or(0, payload_bytes),
        )?;
        self.queued.records.push(record);
        Ok(())
    }
    pub fn seal(&mut self, request: context::SealedContext) -> Result<()> {
        self.reserve(
            payload_bytes(&request.input)
                + payload_bytes(&request.output)
                + request.reads.iter().map(|r| r.content.len()).sum::<usize>(),
        )?;
        self.queued.requests.push(request);
        Ok(())
    }
    pub fn recovering(&mut self, index: &ContextIndex) {
        self.initial = Some(index.clone());
        self.check = true;
        self.dirty = true;
    }
    fn queued(&self) -> bool {
        !self.queued.records.is_empty() || !self.queued.requests.is_empty()
    }
    pub fn active(&self) -> bool {
        self.busy || self.queued() || self.dirty && self.retry.is_none()
    }
    pub fn dispatch(&mut self) -> Result<()> {
        let commit = self.retry.is_none_or(|at| at <= Instant::now());
        if self.busy || !(self.queued() || self.dirty && commit) {
            return Ok(());
        }
        let work = Work {
            writes: std::mem::take(&mut self.queued),
            initial: self.initial.take(),
            commit,
            check: self.check,
        };
        self.bytes = 0;
        self.send
            .as_ref()
            .unwrap()
            .try_send(work)
            .map_err(|_| KernelError::runtime("Archive worker unavailable"))?;
        self.busy = true;
        Ok(())
    }
    pub fn receive(&mut self) -> Option<Update> {
        let update = self.done.try_recv().ok()?;
        self.busy = false;
        self.dirty = update.more;
        if update.revisions.is_err() {
            self.check = true;
            self.dirty = true;
            self.retry = Some(Instant::now() + self.delay);
            self.delay = (self.delay * 2).min(Duration::from_secs(5));
        } else if update.committed {
            self.check &= update.more;
            self.delay = Duration::from_millis(100);
            self.retry = None;
        }
        Some(update)
    }

    pub fn stop(&mut self, git: &GitStore) {
        self.send.take();
        git.stop();
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

fn pending(status: &str) -> bool {
    matches!(status, "pending" | "failed")
}
pub(crate) fn backlog(index: &ContextIndex) -> usize {
    index
        .requests
        .iter()
        .filter(|r| pending(&r.archive))
        .count()
        + index.messages.iter().filter(|m| pending(&m.status)).count()
}

pub(crate) fn recover(index: &mut ContextIndex, root: &Path) -> Result<()> {
    let mut changed = false;
    // A worker may have stamped the local file just before the main loop exited.
    for row in index.messages.iter_mut().filter(|m| pending(&m.status)) {
        let record = context::read_stored(&records_dir(root).join(&row.relative))?;
        if record.id == row.id && record.status == "committed" {
            row.status = record.status;
            row.revision = record.revision;
            changed = true;
        }
    }
    let known = index.messages.iter().map(|r| r.id.as_str()).collect();
    for record in context::records_to_index(root, &known)? {
        index.note_message(&record);
        changed = true;
    }
    let dir = records_dir(root);
    if dir.is_dir() {
        for entry in fs::read_dir(dir)? {
            let entry = entry?;
            if !entry.file_name().to_string_lossy().starts_with("batch_")
                || !entry.file_type()?.is_dir()
            {
                continue;
            }
            let receipt = entry.path().join(".batch");
            if !receipt.is_file() {
                continue;
            }
            let entries: Vec<(String, String, String)> =
                serde_json::from_slice(&fs::read(receipt)?)?;
            for (epoch, instance, request) in entries {
                if !index.requests.iter().any(|r| {
                    r.kernel_epoch == epoch && r.instance_id == instance && r.request_id == request
                }) {
                    let sealed = context::read_manifest(root, &epoch, &instance, &request)?;
                    index.upsert(IndexedRequest::from_sealed(&sealed, "pending"));
                    changed = true;
                }
            }
        }
    }
    if changed {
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
