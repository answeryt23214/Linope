//! Runtime page maps and an address-read cache, never an implicit model prompt.
use super::{
    backends::{
        Append, InMemoryStore, MemoryStore, PageMap, PromptSection, SystemWrite, TurnWrite,
    },
    records::{MemoryRow, STATES, class_of},
};
use crate::scheduler::memory_space::{CLASSES, Selector, outside};
use crate::{KernelError, Result};
use chrono::Utc;
use serde_json::Value;
use std::collections::{BTreeMap, VecDeque};

pub type Holders = Vec<(String, Vec<String>)>;
pub struct MemoryRuntime {
    pub store: Box<dyn MemoryStore>,
    pub cache_blocks: usize,
    pub(crate) results: BTreeMap<String, ProcessResults>,
    pages: BTreeMap<(String, String), PageMap>,
    cache: BTreeMap<(String, String), MemoryRow>,
    cache_order: VecDeque<(String, String)>,
}
impl Default for MemoryRuntime {
    fn default() -> Self {
        Self::new(Box::<InMemoryStore>::default(), 64)
    }
}
impl MemoryRuntime {
    pub fn configured(home: &std::path::Path) -> Result<Self> {
        Ok(Self::new(super::backends::open_store(None, "", home)?, 64))
    }
    pub fn new(store: Box<dyn MemoryStore>, cache_blocks: usize) -> Self {
        Self {
            store,
            cache_blocks,
            results: Default::default(),
            pages: BTreeMap::new(),
            cache: BTreeMap::new(),
            cache_order: VecDeque::new(),
        }
    }
    pub fn append(
        &mut self,
        resource_id: &str,
        holders: &Holders,
        writer: &str,
        request: Append<'_>,
    ) -> Result<String> {
        if !request.row_state.is_empty() && !STATES.contains(&request.row_state) {
            return Err(KernelError::value(format!(
                "Unknown state: {}",
                request.row_state
            )));
        }
        let class = class_of(request.kind)?;
        let scope = request.scope.to_owned();
        let row = self.store.append(resource_id, request)?;
        self.cache_put(resource_id, row.clone(), false);
        self.map(resource_id, &scope, class, &row.real, holders, writer)
    }
    pub fn append_turn(&mut self, id: &str, holders: &Holders, turn: TurnWrite<'_>) -> Result<()> {
        // Resolve every fallible lookup before committing. On replay (including
        // after restart), only current message holders get these two addresses.
        let mut targets = BTreeMap::new();
        for (pid, classes) in holders {
            if classes.iter().any(|class| class == "message") {
                targets.insert(pid.clone(), self.page(pid, id)?.clone());
            }
        }
        let rows = self.store.append_turn(id, turn)?;
        // No fallible operation after the pair's commit point.
        for (pid, page) in &mut targets {
            let messages = page.entry("message".into()).or_default();
            if !messages.contains(&rows[0].real) {
                messages.extend(rows.iter().map(|row| row.real.clone()));
            }
            self.pages.insert((pid.clone(), id.into()), page.clone());
        }
        for row in rows {
            self.cache_put(id, row, false);
        }
        if !targets.is_empty() {
            self.store.publish_turn_pages(id, targets);
        }
        Ok(())
    }
    pub fn write_system(
        &mut self,
        id: &str,
        holders: &Holders,
        writer: &str,
        request: SystemWrite<'_>,
    ) -> Result<()> {
        let scope = request.scope.to_owned();
        if request.name.trim().is_empty() || request.place == Some(0) {
            return Err(crate::KernelError::value(
                "Invalid prompt file name or position",
            ));
        }
        // The stable system address can be prepared before publishing a new row.
        // Failed page writes must never replace the current prompt or its cache.
        self.map(id, &scope, "system", "system", holders, writer)?;
        let row = self.store.write_system(id, request)?;
        self.cache_put(id, row, true);
        Ok(())
    }
    pub fn system_text(&mut self, id: &str) -> Result<String> {
        let text = self.store.system_text(id)?;
        if let Some(row) = self.store.row(id, "system")? {
            self.cache_put(id, row, true);
        }
        Ok(text)
    }
    pub fn take_expired(&mut self, id: &str) -> Vec<PromptSection> {
        self.store.take_expired(id)
    }
    pub fn latest_seq(&mut self, id: &str) -> Result<u64> {
        self.store.seq(id)
    }
    pub fn row(&mut self, id: &str, real: &str) -> Result<Option<MemoryRow>> {
        self.store.row(id, real)
    }
    pub(crate) fn pinned(&mut self, id: &str, real: &str, version: u64) -> Result<MemoryRow> {
        if let Some(row) = self.row(id, real)?
            && row.version == version
        {
            return Ok(row);
        }
        self.historical(id, real, version)?
            .filter(|r| r.version == version)
            .ok_or_else(|| KernelError::value("Context version expired"))
    }
    pub fn historical(&mut self, id: &str, real: &str, version: u64) -> Result<Option<MemoryRow>> {
        self.store.historical(id, real, version)
    }
    pub fn contents(
        &mut self,
        id: &str,
        scope: &str,
        pid: &str,
        selector: &[Selector],
        foreign: &BTreeMap<String, (String, String)>,
    ) -> Result<Vec<Value>> {
        self.system_text(id)?;
        let mut found: Vec<(String, MemoryRow, String)> = Vec::new();
        for target in selector {
            if let Some(memory_name) = &target.scope {
                let (other_id, other_scope) = foreign.get(memory_name).ok_or_else(outside)?;
                let rows = self.store.rows_of(other_id, &target.class_name)?;
                for index in indices(target, rows.len())? {
                    let row = rows[index].clone();
                    self.cache_put(other_id, row.clone(), target.class_name == "system");
                    found.push((
                        format!("{memory_name}/{}/{index}", target.class_name),
                        row,
                        other_scope.clone(),
                    ));
                }
            } else {
                let rows = self
                    .page(pid, id)?
                    .get(&target.class_name)
                    .cloned()
                    .unwrap_or_default();
                for index in indices(target, rows.len())? {
                    let real = &rows[index];
                    if let Some(row) = self.load(id, real, target.class_name == "system")? {
                        found.push((format!("{}/{index}", target.class_name), row, scope.into()));
                    }
                }
            }
        }
        found.sort_by(|left, right| {
            (&left.1.time, left.1.seq, &left.2).cmp(&(&right.1.time, right.1.seq, &right.2))
        });
        Ok(found
            .into_iter()
            .map(|(address, row, scope)| row.view(&address, &scope))
            .collect())
    }
    pub fn release_resource(&mut self, id: &str) -> Result<()> {
        self.store.drop_pages(id)?;
        self.pages.retain(|(_, stored), _| stored != id);
        self.cache_order.retain(|(stored, _)| stored != id);
        self.cache.retain(|(stored, _), _| stored != id);
        Ok(())
    }
    pub fn cache_resident(&self, id: &str) -> Vec<String> {
        self.cache_order
            .iter()
            .filter(|(stored, _)| stored == id)
            .map(|(_, real)| real.clone())
            .collect()
    }
    fn map(
        &mut self,
        id: &str,
        scope: &str,
        class: &str,
        real: &str,
        holders: &Holders,
        writer: &str,
    ) -> Result<String> {
        let fallback = vec![(writer.into(), CLASSES.iter().map(|s| (*s).into()).collect())];
        let targets = if holders.is_empty() {
            &fallback
        } else {
            holders
        };
        let mut address = String::new();
        for (pid, classes) in targets {
            if !classes.iter().any(|item| item == class) {
                continue;
            }
            let pages = self.page(pid, id)?;
            let rows = pages.entry(class.into()).or_default();
            if class != "system" || !rows.iter().any(|item| item == real) {
                rows.push(real.into());
            }
            let index = rows.len() - 1;
            let saved = pages.clone();
            self.store.save_page(pid, id, saved)?;
            if pid == writer {
                address = if scope.is_empty() {
                    format!("{class}/{index}")
                } else {
                    format!("{scope}/{class}/{index}")
                };
            }
        }
        Ok(address)
    }
    fn page(&mut self, pid: &str, id: &str) -> Result<&mut PageMap> {
        let key = (pid.into(), id.into());
        if !self.pages.contains_key(&key) {
            let pages = self.store.load_page(pid, id)?;
            self.pages.insert(key.clone(), pages);
        }
        Ok(self.pages.get_mut(&key).unwrap())
    }
    fn load(&mut self, id: &str, real: &str, pinned: bool) -> Result<Option<MemoryRow>> {
        let key = (id.into(), real.into());
        if let Some(row) = self.cache.get(&key).cloned() {
            self.cache_touch(&key);
            return Ok(Some(row));
        }
        let row = self.store.row(id, real)?;
        if let Some(row) = &row {
            self.cache_put(id, row.clone(), pinned);
        }
        Ok(row)
    }
    fn cache_put(&mut self, id: &str, row: MemoryRow, pinned: bool) {
        let key = (id.into(), row.real.clone());
        self.cache.insert(key.clone(), row);
        self.cache_touch(&key);
        if pinned {
            return;
        }
        while self.cache_order.len() > self.cache_blocks {
            let victim = self.cache_order.pop_front().unwrap();
            if victim == key {
                self.cache_order.push_back(victim);
                break;
            }
            self.cache.remove(&victim);
        }
    }
    fn cache_touch(&mut self, key: &(String, String)) {
        self.cache_order.retain(|item| item != key);
        self.cache_order.push_back(key.clone());
    }
}
fn indices(target: &Selector, length: usize) -> Result<std::ops::Range<usize>> {
    match target.start {
        None => Ok(0..length),
        Some(start) => {
            let end = target.end.unwrap_or(start);
            if start >= length || end >= length {
                return Err(outside());
            }
            Ok(start..end + 1)
        }
    }
}
pub fn now() -> String {
    Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Micros, false)
}

// Tool output belongs to the calling instance, never to all holders of a shared page.
pub(crate) struct ToolResult {
    pub reference: String,
    pub source: String,
    pub grant: String,
    pub memory: String,
    pub policy: u64,
    pub turn: String,
    pub committed: bool,
    pub text: std::sync::Arc<String>,
    pub label: String,
    pub lines: usize,
}
#[derive(Default)]
pub(crate) struct ProcessResults {
    pub entries: VecDeque<ToolResult>,
    bytes: usize,
}
impl ProcessResults {
    pub fn store(&mut self, item: ToolResult, limit: usize) -> bool {
        let size = item.text.len() + item.label.len() + 512;
        if size > limit {
            return false;
        }
        // A turn reading a range pins that exact body until the turn finishes.
        let available = |e: &ToolResult| e.committed && std::sync::Arc::strong_count(&e.text) == 1;
        if self.bytes + size > limit
            && self
                .entries
                .iter()
                .filter(|e| !available(e))
                .map(|e| e.text.len() + e.label.len() + 512)
                .sum::<usize>()
                + size
                > limit
        {
            return false;
        }
        while self.bytes + size > limit {
            let Some(i) = self.entries.iter().position(available) else {
                return false;
            };
            let old = self.entries.remove(i).unwrap();
            self.bytes -= old.text.len() + old.label.len() + 512;
        }
        self.bytes += size;
        self.entries.push_back(item);
        true
    }
    pub fn finish(&mut self, turn: &str, commit: bool) {
        self.entries.retain_mut(|e| {
            if e.turn != turn {
                return true;
            }
            if commit {
                e.committed = true;
                true
            } else {
                self.bytes -= e.text.len() + e.label.len() + 512;
                false
            }
        });
    }
}

#[test]
fn result_budget_protects_uncommitted_turns_and_releases_cancelled_output() {
    let make = |turn: &str| ToolResult {
        reference: turn.into(),
        source: "reader".into(),
        grant: "read".into(),
        memory: "chat".into(),
        policy: 1,
        turn: turn.into(),
        committed: false,
        text: "x".repeat(512).into(),
        label: String::new(),
        lines: 1,
    };
    let mut store = ProcessResults::default();
    assert!(store.store(make("a"), 2048));
    assert!(store.store(make("b"), 2048));
    assert!(!store.store(make("c"), 2048));
    store.finish("b", true);
    let reading = store.entries[1].text.clone();
    assert!(!store.store(make("c"), 2048));
    assert_eq!(reading.len(), 512);
    drop(reading);
    assert!(store.store(make("c"), 2048));
    assert_eq!(store.entries[0].turn, "a");
    assert_eq!(store.entries[1].turn, "c");
    store.finish("a", false);
    store.finish("c", false);
    assert_eq!(store.bytes, 0);
    assert!(store.entries.is_empty());
}
