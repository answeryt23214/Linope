use serde::Deserialize;
use std::num::NonZeroUsize;

/// Only the installed declaration can opt a process into parallel execution.
#[derive(Clone, Copy, Debug, Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Scheduling {
    pub thread_safe: bool,
    pub capacity: Option<NonZeroUsize>,
    pub context_limit: Option<NonZeroUsize>,
}
impl Scheduling {
    pub fn capacity(self) -> usize {
        if self.thread_safe {
            self.capacity.map_or(usize::MAX, NonZeroUsize::get)
        } else {
            1
        }
    }
}
