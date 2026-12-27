//! One writer per workspace. Only the worker invokes Git on the write path.
use super::{
    context::{self, manifest_body},
    paths::{history_dir, records_dir, safe_key},
};
use crate::{KernelError, Result, scheduler::memory_space::ContextRef};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::{Path, PathBuf},
    process::{Command, Stdio},
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::{Duration, Instant},
};

pub(crate) enum Job {
    Record {
        id: String,
        relative: String,
    },
    Request {
        epoch: String,
        instance: String,
        request: String,
    },
}
impl Job {
    pub fn key(&self) -> String {
        match self {
            Self::Record { id, .. } => format!("record={id}"),
            Self::Request {
                epoch,
                instance,
                request,
            } => format!("sealed={}", serde_json::json!([epoch, instance, request])),
        }
    }
}

#[derive(Clone)]
pub struct GitStore {
    pub root: PathBuf,
    cancelled: Arc<AtomicBool>,
}

impl GitStore {
    pub fn open(workspace_root: &Path) -> Result<Self> {
        Ok(Self {
            root: std::path::absolute(history_dir(workspace_root))?,
            cancelled: Arc::default(),
        })
    }

    pub(crate) fn stop(&self) {
        self.cancelled.store(true, Ordering::Release);
    }

    fn check_running(&self) -> Result<()> {
        if self.cancelled.load(Ordering::Acquire) {
            return Err(KernelError::runtime("Archive worker stopped"));
        }
        Ok(())
    }

    pub(crate) fn initialize(&self) -> Result<()> {
        fs::create_dir_all(&self.root)?;
        if !self.root.join(".git").is_dir() {
            self.git(&["init", "--quiet"])?;
        }
        Ok(())
    }

    /// Resolve a whole retry window with one history query. An error is never
    /// evidence of an absent commit. Old single-record commits used inline IDs.
    pub(crate) fn committed(&self, jobs: &[Job]) -> Result<BTreeMap<String, String>> {
        let log = self.git(&["log", "--all", "--format=%H%x00%B%x00"])?;
        let keys: BTreeSet<_> = jobs.iter().map(Job::key).collect();
        let mut found = BTreeMap::new();
        let mut fields = log.split('\0');
        while let (Some(rev), Some(message)) = (fields.next(), fields.next()) {
            let rev = rev.trim();
            let mut note = |key: &str| {
                if keys.contains(key) {
                    found
                        .entry(key.to_owned())
                        .or_insert_with(|| rev.to_owned());
                }
            };
            if message.starts_with("producer=") {
                if let Some(id) = message.split_whitespace().last() {
                    note(id);
                }
            } else if message.starts_with("pid=") {
                for job in jobs {
                    if let Job::Request {
                        instance, request, ..
                    } = job
                        && message
                            .contains(&format!(" instance={instance} request={request} tasks="))
                    {
                        note(&job.key());
                    }
                }
            } else {
                for line in message.lines() {
                    note(line);
                }
            }
        }
        Ok(found)
    }

    fn stage(&self, root: &Path, job: &Job, paths: &mut BTreeSet<String>) -> Result<()> {
        self.check_running()?;
        let mut put = |relative: String, text: String| -> Result<()> {
            if paths.insert(relative.clone()) {
                write_atomic(&self.root.join(&relative), &text)?;
            }
            Ok(())
        };
        match job {
            Job::Record { id, relative } => {
                let record = context::read_stored(&records_dir(root).join(relative))?;
                if &record.id != id || record.relative != *relative {
                    return Err(KernelError::value("Archive record identity mismatch"));
                }
                if let Some(hash) = &record.message.body_ref {
                    let text = fs::read_to_string(
                        records_dir(root)
                            .join("bodies")
                            .join(format!("{hash}.json")),
                    )?;
                    if Self::object_hash(&text) != *hash {
                        return Err(KernelError::value("Archive body mismatch"));
                    }
                    put(format!("objects/{hash}.json"), text)?;
                }
                put(
                    format!("records/{relative}"),
                    serde_json::to_string_pretty(&record)?,
                )?;
            }
            Job::Request {
                epoch,
                instance,
                request,
            } => {
                let sealed = context::read_manifest(root, epoch, instance, request)?;
                put(
                    format!(
                        "processes/{}/requests/{}/manifest.json",
                        safe_key(instance),
                        safe_key(request)
                    ),
                    serde_json::to_string_pretty(&manifest_body(&sealed))?,
                )?;
                for item in &sealed.reads {
                    if !item.content.is_empty() {
                        let body = reference_body(item);
                        put(
                            format!("objects/reads/{}.json", Self::object_hash(&body)),
                            body,
                        )?;
                    }
                }
                if !sealed.output.is_null() {
                    let text = sealed.output.to_string();
                    put(format!("objects/{}.json", Self::object_hash(&text)), text)?;
                }
            }
        }
        Ok(())
    }

    pub(crate) fn commit(&self, root: &Path, jobs: &[&Job]) -> Result<String> {
        let mut paths = BTreeSet::new();
        let mut message = format!("Archive {} context entries\n\n", jobs.len());
        for job in jobs {
            self.stage(root, job, &mut paths)?;
            message.push_str(&job.key());
            message.push('\n');
        }
        // Keep paths and IDs off the Windows command line. --only excludes
        // unrelated staged changes, including those left by an interrupted add.
        let meta = self.root.join(".git");
        fs::write(
            meta.join("linope-paths"),
            paths.into_iter().collect::<Vec<_>>().join("\0"),
        )?;
        fs::write(meta.join("linope-message"), message)?;
        let files = "--pathspec-from-file=.git/linope-paths";
        self.git(&["add", files, "--pathspec-file-nul"])?;
        self.git(&[
            "-c",
            "user.name=linope-archive",
            "-c",
            "user.email=archive@linope.local",
            "commit",
            "--quiet",
            "--only",
            "--no-gpg-sign",
            "-F",
            ".git/linope-message",
            files,
            "--pathspec-file-nul",
        ])?;
        let head = self.git(&["rev-parse", "--verify", "HEAD"])?;
        Ok(head.trim().to_owned())
    }

    pub fn read_object(&self, revision: &str, hash: &str) -> Result<String> {
        self.git(&["show", &format!("{revision}:objects/{hash}.json")])
    }

    pub(crate) fn read_manifest(
        &self,
        revision: &str,
        instance: &str,
        request: &str,
    ) -> Result<context::SealedContext> {
        let path = format!(
            "{revision}:processes/{}/requests/{}/manifest.json",
            safe_key(instance),
            safe_key(request)
        );
        Ok(serde_json::from_str(&self.git(&["show", &path])?)?)
    }
    pub(crate) fn read_reference(&self, revision: &str, item: &ContextRef) -> Result<String> {
        let hash = Self::object_hash(&reference_body(item));
        self.read_object(revision, &format!("reads/{hash}"))
            .or_else(|_| self.read_object(revision, &Self::object_hash(&item.content)))
    }

    pub fn object_hash(content: &str) -> String {
        content_hash(content.as_bytes())
    }

    fn git(&self, args: &[&str]) -> Result<String> {
        self.check_running()?;
        // File-backed capture keeps a verbose Git process from blocking on a
        // full stdout/stderr pipe while we enforce its deadline.
        let scratch = self.root.parent().unwrap().join("runtime");
        fs::create_dir_all(&scratch)?;
        let out = scratch.join(format!("git-{}", crate::resource::lease::random_hex(8)));
        let err = out.with_extension("err");
        let result = (|| {
            let mut command = Command::new("git");
            command
                .current_dir(&self.root)
                .env("GIT_DIR", self.root.join(".git"))
                .env("GIT_WORK_TREE", &self.root)
                .env_remove("GIT_INDEX_FILE")
                .env("GIT_TERMINAL_PROMPT", "0")
                .args([
                    "--literal-pathspecs",
                    "-c",
                    "core.hooksPath=.git/linope-no-hooks",
                    "-c",
                    "core.autocrlf=false",
                    "-c",
                    "core.longpaths=true",
                ])
                .args(args)
                .stdin(Stdio::null())
                .stdout(fs::File::create(&out)?)
                .stderr(fs::File::create(&err)?);
            crate::environment::compute::hide_window(&mut command);
            let mut child = command.spawn()?;
            let start = Instant::now();
            let status = loop {
                match child.try_wait() {
                    Ok(Some(status)) => break status,
                    Ok(None)
                        if start.elapsed() < Duration::from_secs(15)
                            && self.check_running().is_ok() =>
                    {
                        std::thread::sleep(Duration::from_millis(5));
                    }
                    _ => {
                        let _ = child.kill();
                        let _ = child.wait();
                        return Err(KernelError::runtime(
                            "Git command timed out or was cancelled",
                        ));
                    }
                }
            };
            if !status.success() {
                return Err(KernelError::runtime(format!(
                    "Git {status}: {}",
                    String::from_utf8_lossy(&fs::read(&err)?).trim()
                )));
            }
            Ok(fs::read_to_string(&out)?)
        })();
        let _ = fs::remove_file(out);
        let _ = fs::remove_file(err);
        result
    }
}

fn reference_body(item: &ContextRef) -> String {
    json!({"resource_id":item.resource_id,"real_record_id":item.real_record_id,
        "version":item.version,"content":item.content})
    .to_string()
}

fn content_hash(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}
fn write_atomic(path: &Path, text: &str) -> Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let tmp = path.with_extension("tmp");
    fs::write(&tmp, text)?;
    fs::rename(&tmp, path)?;
    Ok(())
}
pub fn snapshot_hash(value: &Value) -> String {
    content_hash(value.to_string().as_bytes())
}
