//! One local Git worker. It commits files that were already written.

use super::context::{SealedContext, StoredRecord, manifest_body};
use super::mailbox::{history_dir, records_dir, safe_key};
use crate::{KernelError, Result};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    fs,
    path::{Path, PathBuf},
    process::Command,
    sync::Mutex,
};

pub struct GitStore {
    pub root: PathBuf,
    pub available: bool,
    lock: Mutex<()>,
}

impl GitStore {
    pub fn open(workspace_root: &Path) -> Result<Self> {
        let root = history_dir(workspace_root);
        fs::create_dir_all(root.join("processes"))?;
        fs::create_dir_all(root.join("objects"))?;
        let available = if root.join(".git").is_dir() {
            true
        } else {
            git(&root, &["init"]).is_ok()
        };
        Ok(Self {
            root,
            available,
            lock: Mutex::new(()),
        })
    }
    pub fn commit_sealed(&self, sealed: &SealedContext) -> Result<String> {
        let _guard = self.lock.lock().expect("git worker poisoned");
        if !self.available {
            return Err(KernelError::runtime("git is not available"));
        }
        let instance = safe_key(&sealed.instance_id);
        let request = safe_key(&sealed.request_id);
        let request_dir = self
            .root
            .join("processes")
            .join(&instance)
            .join("requests")
            .join(&request);
        fs::create_dir_all(&request_dir)?;
        let mut listed = Vec::new();
        let manifest = manifest_body(sealed);
        let manifest_path = request_dir.join("manifest.json");
        write_atomic(&manifest_path, &serde_json::to_string_pretty(&manifest)?)?;
        listed.push(relative(&self.root, &manifest_path)?);
        for item in &sealed.reads {
            if item.content.is_empty() {
                continue;
            }
            let hash = content_hash(item.content.as_bytes());
            let object = self.root.join("objects").join(format!("{hash}.json"));
            let body = serde_json::json!({
                "resource_id": item.resource_id,
                "real_record_id": item.real_record_id,
                "version": item.version,
                "content": item.content,
            });
            write_atomic(&object, &serde_json::to_string(&body)?)?;
            listed.push(relative(&self.root, &object)?);
        }
        if !sealed.output.is_null() {
            let text = sealed.output.to_string();
            let hash = content_hash(text.as_bytes());
            let object = self.root.join("objects").join(format!("{hash}.json"));
            write_atomic(&object, &text)?;
            listed.push(relative(&self.root, &object)?);
        }
        let mut add = vec!["add".to_string(), "--".to_string()];
        add.extend(listed.iter().cloned());
        let add_args: Vec<&str> = add.iter().map(String::as_str).collect();
        git(&self.root, &add_args)?;
        let message = format!(
            "pid={} instance={} request={} tasks={}",
            sealed.pid,
            sealed.instance_id,
            sealed.request_id,
            sealed.task_ids.join(",")
        );
        match git(
            &self.root,
            &[
                "-c",
                "user.name=linope-archive",
                "-c",
                "user.email=archive@linope.local",
                "commit",
                "-m",
                &message,
            ],
        ) {
            Ok(_) => {}
            Err(error)
                if error.message.contains("nothing to commit")
                    || error.message.contains("nothing added") => {}
            Err(error) => return Err(error),
        }
        let head = git(&self.root, &["rev-parse", "HEAD"])?;
        Ok(head.trim().to_string())
    }
    pub fn find_commit(&self, instance_id: &str, request_id: &str) -> Result<Option<String>> {
        if !self.available {
            return Ok(None);
        }
        let pattern = format!("instance={instance_id}");
        let request = format!("request={request_id}");
        match git(
            &self.root,
            &[
                "log",
                "-n",
                "1",
                "--format=%H",
                &format!("--grep={pattern}"),
                &format!("--grep={request}"),
                "--all-match",
            ],
        ) {
            Ok(text) if !text.trim().is_empty() => Ok(Some(text.trim().to_string())),
            Ok(_) => Ok(None),
            Err(_) => Ok(None),
        }
    }
    pub fn read_object(&self, revision: &str, hash: &str) -> Result<String> {
        if !self.available {
            return Err(KernelError::runtime("git is not available"));
        }
        let spec = format!("{revision}:objects/{hash}.json");
        git(&self.root, &["show", &spec])
    }
    pub fn object_hash(content: &str) -> String {
        content_hash(content.as_bytes())
    }
    pub fn commit_record(&self, fs_root: &Path, record: &StoredRecord) -> Result<String> {
        let _guard = self.lock.lock().expect("git worker poisoned");
        if !self.available {
            return Err(KernelError::runtime("git is not available"));
        }
        let mut listed = Vec::new();
        let dest = self.root.join("records").join(&record.relative);
        fs::create_dir_all(dest.parent().unwrap())?;
        write_atomic(&dest, &serde_json::to_string_pretty(record)?)?;
        listed.push(relative(&self.root, &dest)?);
        if let Some(hash) = &record.message.body_ref {
            let source = records_dir(fs_root)
                .join("bodies")
                .join(format!("{hash}.json"));
            if source.is_file() {
                let object = self.root.join("objects").join(format!("{hash}.json"));
                write_atomic(&object, &fs::read_to_string(source)?)?;
                listed.push(relative(&self.root, &object)?);
            }
        }
        let mut add = vec!["add".to_string(), "--".to_string()];
        add.extend(listed);
        let add_args: Vec<&str> = add.iter().map(String::as_str).collect();
        git(&self.root, &add_args)?;
        let producer = &record.producer;
        let message = format!(
            "producer={} capability={} instance={} request={} record={}",
            producer.kind,
            producer.capability,
            producer.instance_id,
            producer.request_id,
            record.id
        );
        match git(
            &self.root,
            &[
                "-c",
                "user.name=linope-archive",
                "-c",
                "user.email=archive@linope.local",
                "commit",
                "-m",
                &message,
            ],
        ) {
            Ok(_) => {}
            Err(error)
                if error.message.contains("nothing to commit")
                    || error.message.contains("nothing added") => {}
            Err(error) => return Err(error),
        }
        let head = git(&self.root, &["rev-parse", "HEAD"])?;
        Ok(head.trim().to_string())
    }
    pub fn find_record(&self, record_id: &str) -> Result<Option<String>> {
        if !self.available {
            return Ok(None);
        }
        let pattern = format!("record={record_id}");
        match git(
            &self.root,
            &[
                "log",
                "-n",
                "1",
                "--format=%H",
                &format!("--grep={pattern}"),
            ],
        ) {
            Ok(text) if !text.trim().is_empty() => Ok(Some(text.trim().to_string())),
            _ => Ok(None),
        }
    }
}

fn content_hash(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    digest.iter().map(|byte| format!("{byte:02x}")).collect()
}
fn relative(root: &Path, path: &Path) -> Result<String> {
    path.strip_prefix(root)
        .map(|path| path.to_string_lossy().replace('\\', "/"))
        .map_err(|_| KernelError::value("The archive path left the history repository"))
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
fn git(root: &Path, args: &[&str]) -> Result<String> {
    let mut command = Command::new("git");
    command.args(args).current_dir(root);
    crate::environment::compute::hide_window(&mut command);
    let output = command
        .output()
        .map_err(|error| KernelError::runtime(format!("git is not available: {error}")))?;
    let text = String::from_utf8_lossy(&output.stdout).to_string()
        + &String::from_utf8_lossy(&output.stderr);
    if output.status.success() {
        Ok(text)
    } else {
        Err(KernelError::runtime(text))
    }
}

pub fn snapshot_hash(value: &Value) -> String {
    content_hash(value.to_string().as_bytes())
}
