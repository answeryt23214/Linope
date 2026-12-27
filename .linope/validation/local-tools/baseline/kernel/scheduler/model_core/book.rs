//! Logical task queue; model calls are not preempted inside inference.
use std::collections::{BTreeMap, BTreeSet, HashMap, TryReserveError, VecDeque};

pub(crate) fn try_key(key: &str) -> Result<String, TryReserveError> {
    let mut copy = String::new();
    copy.try_reserve_exact(key.len())?;
    copy.push_str(key);
    Ok(copy)
}

#[derive(Debug, Default)]
pub struct Book {
    // Absolute slots survive a pop_front. A withdrawal leaves a hole, not
    // a stale key that could grant a later admission with the same id.
    ready: VecDeque<Option<String>>,
    head: usize,
    slots: HashMap<String, usize>,
    using: BTreeMap<String, usize>,
    waiting: BTreeSet<String>,
    #[cfg(test)]
    pub(crate) fail_next_reserve: bool,
}
impl Book {
    pub fn state(&self, key: &str) -> &str {
        if self.slots.contains_key(key) {
            "ready"
        } else if self.using.contains_key(key) {
            "using_model"
        } else if self.waiting.contains(key) {
            "waiting"
        } else {
            ""
        }
    }
    pub fn known(&self, key: &str) -> bool {
        !self.state(key).is_empty()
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
        self.ready.iter().flatten().cloned().collect()
    }
    pub fn peek_ready(&self) -> Option<&str> {
        self.ready.front()?.as_deref()
    }
    pub fn admit(&mut self, key: &str) {
        self.try_admit(key).expect("model queue allocation failed");
    }
    pub(crate) fn try_admit(&mut self, key: &str) -> Result<(), TryReserveError> {
        self.ready.try_reserve(1)?;
        #[cfg(test)]
        if std::mem::take(&mut self.fail_next_reserve) {
            // Exercise the actual reserve error path without exhausting memory.
            self.slots.try_reserve(usize::MAX)?;
        }
        self.slots.try_reserve(1)?;
        let slot_key = try_key(key)?;
        let queued = try_key(key)?;
        self.finish(key);
        self.slots
            .insert(slot_key, self.head.wrapping_add(self.ready.len()));
        self.ready.push_back(Some(queued));
        Ok(())
    }
    fn remove_ready(&mut self, key: &str) -> Option<String> {
        let slot = self.slots.remove(key)?;
        let removed = self.ready[slot.wrapping_sub(self.head)].take();
        self.trim_ready();
        removed
    }
    fn trim_ready(&mut self) {
        while self.ready.front().is_some_and(Option::is_none) {
            self.ready.pop_front();
            self.head = self.head.wrapping_add(1);
        }
        // Charge each linear compaction to at least as many holes as live
        // entries. This also bounds storage if the head stays blocked.
        if self.ready.len() / 2 >= self.slots.len() && !self.ready.is_empty() {
            self.ready.retain(Option::is_some);
            self.head = 0;
            for (index, id) in self.ready.iter().flatten().enumerate() {
                *self.slots.get_mut(id).unwrap() = index;
            }
        }
    }
    pub fn grant(&mut self, core: usize, key: Option<&str>) -> Option<String> {
        if self.using.values().any(|value| *value == core) {
            return None;
        }
        let key = match key {
            Some(key) => self.remove_ready(key)?,
            None => {
                let key = self.ready.front_mut()?.take()?;
                self.slots.remove(&key);
                self.trim_ready();
                key
            }
        };
        self.using.insert(key.clone(), core);
        Some(key)
    }
    pub fn begin_wait(&mut self, key: &str) {
        self.finish(key);
        self.waiting.insert(key.into());
    }
    pub fn finish_wait(&mut self, key: &str) {
        self.admit(key);
    }
    pub fn finish(&mut self, key: &str) {
        self.using.remove(key);
        self.waiting.remove(key);
        self.remove_ready(key);
    }
}
