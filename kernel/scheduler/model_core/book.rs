//! Logical task queue; model calls are not preempted inside inference.
use std::collections::{BTreeMap, BTreeSet, VecDeque};

#[derive(Debug, Default)]
pub struct Book {
    ready: VecDeque<String>,
    using: BTreeMap<String, usize>,
    waiting: BTreeSet<String>,
    state: BTreeMap<String, String>,
}
impl Book {
    pub fn state(&self, key: &str) -> &str {
        self.state.get(key).map(String::as_str).unwrap_or("")
    }
    pub fn known(&self, key: &str) -> bool {
        self.state.contains_key(key)
    }
    pub fn model_busy(&self) -> bool {
        !self.using.is_empty()
    }
    pub fn using_cores(&self) -> Vec<usize> {
        self.using.values().copied().collect()
    }
    pub fn core_for(&self, key: &str) -> Option<usize> {
        self.using.get(key).copied()
    }
    pub fn ready_keys(&self) -> Vec<String> {
        self.ready.iter().cloned().collect()
    }
    pub fn peek_ready(&self) -> Option<&str> {
        self.ready.front().map(String::as_str)
    }
    pub fn admit(&mut self, key: &str) {
        self.finish(key);
        self.state.insert(key.into(), "ready".into());
        self.ready.push_back(key.into());
    }
    pub fn grant(&mut self, core: usize, key: Option<&str>) -> Option<String> {
        if self.using.values().any(|value| *value == core) {
            return None;
        }
        let key = key
            .map(str::to_owned)
            .or_else(|| self.ready.front().cloned())?;
        let position = self.ready.iter().position(|item| item == &key)?;
        self.ready.remove(position);
        self.using.insert(key.clone(), core);
        self.state.insert(key.clone(), "using_model".into());
        Some(key)
    }
    pub fn begin_wait(&mut self, key: &str) {
        self.finish(key);
        self.waiting.insert(key.into());
        self.state.insert(key.into(), "waiting".into());
    }
    pub fn finish_wait(&mut self, key: &str) {
        self.admit(key);
    }
    pub fn finish(&mut self, key: &str) {
        self.using.remove(key);
        self.waiting.remove(key);
        self.ready.retain(|item| item != key);
        self.state.remove(key);
    }
}
