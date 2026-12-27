//! Memory and local stores, including the existing on-disk JSON/JSONL format.
use super::{
    records::{MemoryRow, TraceMeta, class_of},
    token_meter::estimate_tokens,
};
use crate::{KernelError, Result};
use chrono::{DateTime, NaiveDateTime, Utc};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

pub type PageMap = BTreeMap<String, Vec<String>>;
// Older JSONL files have no marker. New traced explicit writes must not
// become a committed turn merely because they share a trace on reopen.
#[derive(Serialize, Deserialize)]
struct StoredRow<T> {
    #[serde(flatten)]
    row: T,
    #[serde(skip_serializing_if = "Option::is_none")]
    turn: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PromptSection {
    pub name: String,
    pub content: String,
    #[serde(default)]
    pub until: String,
}

pub struct Append<'a> {
    pub scope: &'a str,
    pub kind: &'a str,
    pub content: &'a str,
    pub row_state: &'a str,
    pub when: &'a str,
    pub trace: Option<TraceMeta>,
}
pub struct TurnWrite<'a> {
    pub scope: &'a str,
    pub question: &'a str,
    pub answer: &'a str,
    pub when: &'a str,
    pub trace: TraceMeta,
}
pub struct SystemWrite<'a> {
    pub scope: &'a str,
    pub name: &'a str,
    pub text: &'a str,
    pub place: Option<usize>,
    pub replace: bool,
    pub when: &'a str,
    pub until: &'a str,
}
pub trait MemoryStore: Send {
    fn name(&self) -> &str;
    /// Commit both rows or neither. Replays return the original committed pair.
    fn append_turn(&mut self, id: &str, turn: TurnWrite<'_>) -> Result<[MemoryRow; 2]>;
    /// Infallible publication of derived, runtime-local mappings after commit.
    fn publish_turn_pages(&mut self, id: &str, pages: BTreeMap<String, PageMap>);
    fn append(&mut self, resource_id: &str, request: Append<'_>) -> Result<MemoryRow>;
    fn write_system(&mut self, resource_id: &str, request: SystemWrite<'_>) -> Result<MemoryRow>;
    fn take_expired(&mut self, resource_id: &str) -> Vec<PromptSection>;
    fn row(&mut self, resource_id: &str, real: &str) -> Result<Option<MemoryRow>>;
    fn historical(
        &mut self,
        resource_id: &str,
        real: &str,
        version: u64,
    ) -> Result<Option<MemoryRow>>;
    fn rows_of(&mut self, resource_id: &str, class: &str) -> Result<Vec<MemoryRow>>;
    fn seq(&mut self, resource_id: &str) -> Result<u64>;
    fn system_text(&mut self, resource_id: &str) -> Result<String>;
    fn save_page(&mut self, pid: &str, resource_id: &str, pages: PageMap) -> Result<()>;
    fn load_page(&mut self, pid: &str, resource_id: &str) -> Result<PageMap>;
    fn drop_pages(&mut self, resource_id: &str) -> Result<()>;
}

#[derive(Default, Clone)]
struct MemoryState {
    rows: BTreeMap<String, MemoryRow>,
    turns: BTreeMap<(String, String), [String; 2]>,
    order: BTreeMap<String, Vec<String>>,
    history: Vec<MemoryRow>,
    seq: u64,
    next: BTreeMap<String, u64>,
    prompts: Vec<PromptSection>,
    expired: Vec<PromptSection>,
    system: String,
    scope: String,
}
impl MemoryState {
    fn store_system(
        &mut self,
        sections: Vec<PromptSection>,
        scope: &str,
        when: &str,
        replace: bool,
    ) -> MemoryRow {
        let marked = replace || self.rows.get("system").is_some_and(|row| row.state == "!");
        if let Some(previous) = self.rows.get("system").cloned() {
            self.history.push(previous);
        }
        self.seq += 1;
        self.scope = scope.into();
        self.system = sections
            .iter()
            .filter(|part| !part.content.is_empty())
            .map(|part| part.content.as_str())
            .collect::<Vec<_>>()
            .join("\n\n");
        self.prompts = sections;
        let row = MemoryRow {
            real: "system".into(),
            class_name: "system".into(),
            kind: "system".into(),
            content: self.system.clone(),
            time: when.into(),
            seq: self.seq,
            state: if marked { "!" } else { "" }.into(),
            tokens: estimate_tokens(&self.system),
            version: self.seq,
            trace: None,
        };
        self.rows.insert("system".into(), row.clone());
        let order = self.order.entry("system".into()).or_default();
        if !order.iter().any(|item| item == "system") {
            order.push("system".into());
        }
        row
    }
    fn snapshot(&self) -> Value {
        let mut body = json!({"next":{"message":self.next.get("message").copied().unwrap_or(0),"task":self.next.get("task").copied().unwrap_or(0),"artifact":self.next.get("artifact").copied().unwrap_or(0)},"prompts":self.prompts,"scope":self.scope,"seq":self.seq,"system":self.system});
        if let Some(row) = self.rows.get("system") {
            body["system_seq"] = json!(row.seq);
            body["system_time"] = json!(row.time);
            body["system_tokens"] = json!(row.tokens);
            if !row.state.is_empty() {
                body["system_state"] = json!(row.state);
            }
        }
        body
    }
}

#[derive(Default)]
pub struct InMemoryStore {
    states: BTreeMap<String, MemoryState>,
    pages: BTreeMap<(String, String), PageMap>,
}
impl MemoryStore for InMemoryStore {
    fn append_turn(&mut self, id: &str, turn: TurnWrite<'_>) -> Result<[MemoryRow; 2]> {
        let key = (
            turn.trace.kernel_epoch.clone(),
            turn.trace.request_id.clone(),
        );
        if let Some(state) = self.states.get(id)
            && let Some(ids) = state.turns.get(&key)
        {
            return Ok(ids.clone().map(|real| state.rows[&real].clone()));
        }
        let mut append = |kind, content| {
            self.append(
                id,
                Append {
                    scope: turn.scope,
                    kind,
                    content,
                    row_state: "",
                    when: turn.when,
                    trace: Some(turn.trace.clone()),
                },
            )
        };
        let rows = [
            append("user", turn.question)?,
            append("model", turn.answer)?,
        ];
        self.states
            .get_mut(id)
            .unwrap()
            .turns
            .insert(key, [rows[0].real.clone(), rows[1].real.clone()]);
        Ok(rows)
    }
    fn publish_turn_pages(&mut self, id: &str, pages: BTreeMap<String, PageMap>) {
        for (pid, page) in pages {
            self.pages.insert((pid, id.into()), page);
        }
    }
    fn name(&self) -> &str {
        "memory"
    }
    fn append(&mut self, resource_id: &str, request: Append<'_>) -> Result<MemoryRow> {
        let class = class_of(request.kind)?;
        let state = self.states.entry(resource_id.into()).or_default();
        let number = state.next.entry(class.into()).or_default();
        let real = format!("{class}/{number}");
        *number += 1;
        state.seq += 1;
        state.scope = request.scope.into();
        let row = MemoryRow {
            real: real.clone(),
            class_name: class.into(),
            kind: request.kind.into(),
            content: request.content.into(),
            time: request.when.into(),
            seq: state.seq,
            state: request.row_state.into(),
            tokens: estimate_tokens(request.content),
            version: state.seq,
            trace: request.trace.clone(),
        };
        state.rows.insert(real.clone(), row.clone());
        state.order.entry(class.into()).or_default().push(real);
        Ok(row)
    }
    fn write_system(&mut self, resource_id: &str, request: SystemWrite<'_>) -> Result<MemoryRow> {
        let name = request.name.trim();
        if name.is_empty() {
            return Err(KernelError::value("Missing file"));
        }
        if request.place == Some(0) {
            return Err(KernelError::value("Count starts at 1"));
        }
        let state = self.states.entry(resource_id.into()).or_default();
        let mut sections = if request.replace {
            Vec::new()
        } else {
            state.prompts.clone()
        };
        let previous = sections.iter().position(|item| {
            #[cfg(windows)]
            {
                item.name.eq_ignore_ascii_case(name)
            }
            #[cfg(not(windows))]
            {
                item.name == name
            }
        });
        if let Some(index) = previous {
            sections.remove(index);
        }
        let position = if request.replace {
            0
        } else {
            request
                .place
                .map(|place| place - 1)
                .or(previous)
                .unwrap_or(sections.len())
                .min(sections.len())
        };
        sections.insert(
            position,
            PromptSection {
                name: name.into(),
                content: request.text.into(),
                until: request.until.into(),
            },
        );
        Ok(state.store_system(sections, request.scope, request.when, request.replace))
    }
    fn take_expired(&mut self, resource_id: &str) -> Vec<PromptSection> {
        self.states
            .get_mut(resource_id)
            .map(|state| std::mem::take(&mut state.expired))
            .unwrap_or_default()
    }
    fn row(&mut self, resource_id: &str, real: &str) -> Result<Option<MemoryRow>> {
        Ok(self
            .states
            .get(resource_id)
            .and_then(|state| state.rows.get(real))
            .cloned())
    }
    fn historical(
        &mut self,
        resource_id: &str,
        real: &str,
        version: u64,
    ) -> Result<Option<MemoryRow>> {
        Ok(self.states.get(resource_id).and_then(|state| {
            state
                .history
                .iter()
                .rev()
                .find(|row| row.real == real && row.version == version)
                .cloned()
        }))
    }
    fn rows_of(&mut self, resource_id: &str, class: &str) -> Result<Vec<MemoryRow>> {
        let Some(state) = self.states.get(resource_id) else {
            return Ok(Vec::new());
        };
        Ok(state
            .order
            .get(class)
            .into_iter()
            .flatten()
            .filter_map(|real| state.rows.get(real).cloned())
            .collect())
    }
    fn seq(&mut self, resource_id: &str) -> Result<u64> {
        Ok(self.states.get(resource_id).map_or(0, |state| state.seq))
    }
    fn system_text(&mut self, resource_id: &str) -> Result<String> {
        let Some(state) = self.states.get_mut(resource_id) else {
            return Ok(String::new());
        };
        let now = Utc::now();
        let (expired, kept): (Vec<_>, Vec<_>) = state
            .prompts
            .clone()
            .into_iter()
            .partition(|section| expired_at(&section.until, now));
        if !expired.is_empty() {
            state.store_system(
                kept,
                &state.scope.clone(),
                &now.to_rfc3339_opts(chrono::SecondsFormat::Micros, false),
                false,
            );
            state.expired.extend(expired);
        }
        Ok(state.system.clone())
    }
    fn save_page(&mut self, pid: &str, resource_id: &str, pages: PageMap) -> Result<()> {
        self.pages.insert((pid.into(), resource_id.into()), pages);
        Ok(())
    }
    fn load_page(&mut self, pid: &str, resource_id: &str) -> Result<PageMap> {
        Ok(self
            .pages
            .get(&(pid.into(), resource_id.into()))
            .cloned()
            .unwrap_or_default())
    }
    fn drop_pages(&mut self, resource_id: &str) -> Result<()> {
        self.pages.retain(|(_, id), _| id != resource_id);
        Ok(())
    }
}

pub struct LocalStore {
    pub path: PathBuf,
    inner: InMemoryStore,
    loaded: BTreeSet<String>,
}
impl LocalStore {
    pub fn new(path: impl Into<PathBuf>) -> Result<Self> {
        let path = path.into();
        fs::create_dir_all(&path)?;
        // Saved page tables are runtime-local even though pages.json is inspectable.
        for entry in fs::read_dir(&path)? {
            let entry = entry?;
            if entry.file_type()?.is_dir() {
                let pages = entry.path().join("pages.json");
                if pages.is_file() {
                    fs::remove_file(pages)?;
                }
            }
        }
        Ok(Self {
            path,
            inner: InMemoryStore::default(),
            loaded: BTreeSet::new(),
        })
    }
    fn folder(&self, resource_id: &str) -> PathBuf {
        self.path.join(folder_name(resource_id))
    }
    fn save_state(&self, resource_id: &str) -> Result<()> {
        replace_json(
            &self.folder(resource_id).join("state.json"),
            &self.inner.states[resource_id].snapshot(),
        )
    }
    fn save_page_snapshot(&self, id: &str) -> Result<()> {
        let snapshot: BTreeMap<_, _> = self
            .inner
            .pages
            .iter()
            .filter(|((_, stored), _)| stored == id)
            .map(|((pid, _), pages)| (pid, pages))
            .collect();
        replace_json(
            &self.folder(id).join("pages.json"),
            &serde_json::to_value(snapshot)?,
        )
    }
    fn ensure(&mut self, resource_id: &str) -> Result<()> {
        if self.loaded.contains(resource_id) {
            return Ok(());
        }
        let folder = self.folder(resource_id);
        let raw = read_json(&folder.join("state.json"))?;
        let mut state = MemoryState {
            scope: raw["scope"].as_str().unwrap_or("").into(),
            seq: raw["seq"].as_u64().unwrap_or(0),
            system: raw["system"].as_str().unwrap_or("").into(),
            ..Default::default()
        };
        for class in ["message", "task", "artifact"] {
            state
                .next
                .insert(class.into(), raw["next"][class].as_u64().unwrap_or(0));
        }
        if let Some(prompts) = raw["prompts"].as_array() {
            for prompt in prompts.iter().filter(|item| item.is_object()) {
                state.prompts.push(PromptSection {
                    name: prompt["name"].as_str().unwrap_or("").into(),
                    content: prompt["content"].as_str().unwrap_or("").into(),
                    until: prompt["until"].as_str().unwrap_or("").into(),
                });
            }
        }
        let rows = folder.join("rows.jsonl");
        if rows.is_file() {
            let mut user: Option<String> = None;
            for line in fs::read_to_string(rows)?
                .lines()
                .filter(|line| !line.trim().is_empty())
            {
                let StoredRow { mut row, turn }: StoredRow<MemoryRow> = serde_json::from_str(line)?;
                let candidate = turn != Some(false) && row.class_name == "message";
                if candidate
                    && row.kind == "model"
                    && let Some(real) = user.take()
                    && let Some(trace) = &row.trace
                    && state.rows[&real].trace == row.trace
                {
                    state.turns.insert(
                        (trace.kernel_epoch.clone(), trace.request_id.clone()),
                        [real, row.real.clone()],
                    );
                }
                user = (candidate && row.kind == "user").then(|| row.real.clone());
                row.version = row.seq;
                state.seq = state.seq.max(row.seq);
                if let Some(next) = state.next.get_mut(&row.class_name)
                    && let Some(number) = row
                        .real
                        .rsplit('/')
                        .next()
                        .and_then(|part| part.parse::<u64>().ok())
                {
                    *next = (*next).max(number + 1);
                }
                state
                    .order
                    .entry(row.class_name.clone())
                    .or_default()
                    .push(row.real.clone());
                state.rows.insert(row.real.clone(), row);
            }
        }
        let system_seq = raw["system_seq"].as_u64().unwrap_or(0);
        if !state.system.is_empty()
            || system_seq != 0
            || raw["system_time"]
                .as_str()
                .is_some_and(|text| !text.is_empty())
        {
            state.rows.insert(
                "system".into(),
                MemoryRow {
                    real: "system".into(),
                    class_name: "system".into(),
                    kind: "system".into(),
                    content: state.system.clone(),
                    time: raw["system_time"].as_str().unwrap_or("").into(),
                    seq: system_seq,
                    state: raw["system_state"].as_str().unwrap_or("").into(),
                    tokens: raw["system_tokens"]
                        .as_u64()
                        .filter(|n| *n != 0)
                        .map_or_else(|| estimate_tokens(&state.system), |n| n as usize),
                    version: system_seq,
                    trace: None,
                },
            );
            state.order.insert("system".into(), vec!["system".into()]);
            state.seq = state.seq.max(system_seq);
        }
        self.inner.states.insert(resource_id.into(), state);
        self.loaded.insert(resource_id.into());
        Ok(())
    }
}
impl MemoryStore for LocalStore {
    fn append_turn(&mut self, id: &str, turn: TurnWrite<'_>) -> Result<[MemoryRow; 2]> {
        self.ensure(id)?;
        let state = &self.inner.states[id];
        let key = (
            turn.trace.kernel_epoch.clone(),
            turn.trace.request_id.clone(),
        );
        if state.turns.contains_key(&key) {
            return self.inner.append_turn(id, turn);
        }
        // Publish both JSONL rows with a single rename. On reopen, ensure()
        // derives sequence counters from the rows even after a stale snapshot.
        let folder = self.folder(id);
        fs::create_dir_all(&folder)?;
        let path = folder.join("rows.jsonl");
        let tmp = folder.join("rows.jsonl.tmp");
        let mut file = fs::File::create(&tmp)?;
        if path.try_exists()? {
            std::io::copy(&mut fs::File::open(&path)?, &mut file)?;
        }
        let before = state.clone();
        let rows = self.inner.append_turn(id, turn)?;
        let write = (|| -> Result<()> {
            for row in &rows {
                serde_json::to_writer(
                    &mut file,
                    &StoredRow {
                        row,
                        turn: Some(true),
                    },
                )?;
                writeln!(file)?;
            }
            file.sync_all()?;
            drop(file);
            fs::rename(&tmp, &path)?;
            Ok(())
        })();
        if let Err(err) = write {
            self.inner.states.insert(id.to_owned(), before);
            let _ = fs::remove_file(tmp);
            return Err(err);
        }
        Ok(rows)
    }
    fn publish_turn_pages(&mut self, id: &str, pages: BTreeMap<String, PageMap>) {
        self.inner.publish_turn_pages(id, pages);
        // pages.json is an inspection mirror, never a recovery/authority source.
        // Replace all holders at once; invalidate a stale mirror on failure.
        // Every replay or later page save retries the entire snapshot.
        if self.save_page_snapshot(id).is_err() {
            let _ = fs::remove_file(self.folder(id).join("pages.json"));
        }
    }
    fn name(&self) -> &str {
        "local"
    }
    fn append(&mut self, id: &str, request: Append<'_>) -> Result<MemoryRow> {
        self.ensure(id)?;
        let row = self.inner.append(id, request)?;
        fs::create_dir_all(self.folder(id))?;
        let mut file = OpenOptions::new()
            .append(true)
            .create(true)
            .open(self.folder(id).join("rows.jsonl"))?;
        let stored = StoredRow {
            row: &row,
            turn: row.trace.as_ref().map(|_| false),
        };
        writeln!(file, "{}", serde_json::to_string(&stored)?)?;
        self.save_state(id)?;
        Ok(row)
    }
    fn write_system(&mut self, id: &str, request: SystemWrite<'_>) -> Result<MemoryRow> {
        self.ensure(id)?;
        let before = self.inner.states[id].clone();
        let row = self.inner.write_system(id, request)?;
        if let Err(error) = self.save_state(id) {
            self.inner.states.insert(id.into(), before);
            return Err(error);
        }
        Ok(row)
    }
    fn take_expired(&mut self, id: &str) -> Vec<PromptSection> {
        self.inner.take_expired(id)
    }
    fn row(&mut self, id: &str, real: &str) -> Result<Option<MemoryRow>> {
        self.ensure(id)?;
        self.inner.row(id, real)
    }
    fn historical(&mut self, id: &str, real: &str, version: u64) -> Result<Option<MemoryRow>> {
        self.ensure(id)?;
        self.inner.historical(id, real, version)
    }
    fn rows_of(&mut self, id: &str, class: &str) -> Result<Vec<MemoryRow>> {
        self.ensure(id)?;
        self.inner.rows_of(id, class)
    }
    fn seq(&mut self, id: &str) -> Result<u64> {
        self.ensure(id)?;
        self.inner.seq(id)
    }
    fn system_text(&mut self, id: &str) -> Result<String> {
        self.ensure(id)?;
        let now = Utc::now();
        if !self.inner.states[id]
            .prompts
            .iter()
            .any(|p| expired_at(&p.until, now))
        {
            return Ok(self.inner.states[id].system.clone());
        }
        let before = self.inner.states[id].clone();
        let text = self.inner.system_text(id)?;
        if let Err(error) = self.save_state(id) {
            self.inner.states.insert(id.into(), before);
            return Err(error);
        }
        Ok(text)
    }
    fn save_page(&mut self, pid: &str, id: &str, pages: PageMap) -> Result<()> {
        self.ensure(id)?;
        self.inner.save_page(pid, id, pages)?;
        self.save_page_snapshot(id)
    }
    fn load_page(&mut self, pid: &str, id: &str) -> Result<PageMap> {
        self.ensure(id)?;
        self.inner.load_page(pid, id)
    }
    fn drop_pages(&mut self, id: &str) -> Result<()> {
        self.inner.drop_pages(id)?;
        let path = self.folder(id).join("pages.json");
        if path.is_file() {
            fs::remove_file(path)?;
        }
        Ok(())
    }
}

fn expired_at(text: &str, now: DateTime<Utc>) -> bool {
    let text = text.trim();
    if text.is_empty() {
        return false;
    }
    let moment = DateTime::parse_from_rfc3339(text)
        .map(|dt| dt.with_timezone(&Utc))
        .ok()
        .or_else(|| {
            NaiveDateTime::parse_from_str(text, "%Y-%m-%dT%H:%M:%S%.f")
                .ok()
                .map(|dt| dt.and_utc())
        })
        .or_else(|| {
            chrono::NaiveDate::parse_from_str(text, "%Y-%m-%d")
                .ok()
                .map(|date| date.and_hms_opt(0, 0, 0).unwrap().and_utc())
        });
    moment.is_some_and(|moment| moment <= now)
}
fn folder_name(id: &str) -> String {
    let mut name = String::new();
    for ch in id.chars() {
        if ch.is_alphanumeric() || "._-".contains(ch) {
            name.push(ch);
        } else {
            name.push_str(&format!("%{:02X}", ch as u32));
        }
    }
    name = name.trim_end_matches([' ', '.']).into();
    let stem = name.split('.').next().unwrap_or("").to_ascii_uppercase();
    let reserved = ["CON", "PRN", "AUX", "NUL"].contains(&stem.as_str())
        || (1..=9).any(|n| stem == format!("COM{n}") || stem == format!("LPT{n}"));
    if name.is_empty() || reserved {
        name.insert(0, '_');
    }
    name
}
pub fn read_json(path: &Path) -> Result<Value> {
    if !path.is_file() {
        return Ok(json!({}));
    }
    let value: Value = serde_json::from_str(&fs::read_to_string(path)?)?;
    if !value.is_object() {
        return Err(KernelError::value("memory state is not an object"));
    }
    Ok(value)
}
pub fn replace_json(path: &Path, value: &Value) -> Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let temporary = path.with_extension(format!(
        "{}.tmp",
        path.extension().and_then(|ext| ext.to_str()).unwrap_or("")
    ));
    fs::write(&temporary, serde_json::to_vec(value)?)?;
    fs::rename(temporary, path)?;
    Ok(())
}
pub fn configured_backend(home: &Path) -> Result<(String, String)> {
    let raw = read_json(&home.join(".linope/memory-backend.json"))?;
    let name = raw["name"]
        .as_str()
        .filter(|name| !name.is_empty())
        .unwrap_or("memory");
    if name == "sqlite" {
        return Ok(("memory".into(), String::new()));
    }
    Ok((name.into(), raw["path"].as_str().unwrap_or("").into()))
}
pub fn write_backend_config(name: &str, path: &str, home: &Path) -> Result<PathBuf> {
    let target = home.join(".linope/memory-backend.json");
    replace_json(&target, &json!({"name":name,"path":path}))?;
    Ok(target)
}
pub fn use_backend(name: &str, path: &str, home: &Path) -> Result<()> {
    if name == "local" {
        std::fs::create_dir_all(home.join(path))?;
    }
    write_backend_config(name, path, home)?;
    Ok(())
}
pub fn open_store(name: Option<&str>, path: &str, home: &Path) -> Result<Box<dyn MemoryStore>> {
    let (configured, location) = configured_backend(home)?;
    let name = name.filter(|name| !name.is_empty()).unwrap_or(&configured);
    let path = if path.is_empty() { &location } else { path };
    match name {
        "memory" => Ok(Box::<InMemoryStore>::default()),
        "local" if path.trim().is_empty() => {
            Err(KernelError::value("local backend requires a path"))
        }
        "local" => Ok(Box::new(LocalStore::new(home.join(path))?)),
        _ => Err(KernelError::value(format!(
            "Unknown memory backend: {name}"
        ))),
    }
}
