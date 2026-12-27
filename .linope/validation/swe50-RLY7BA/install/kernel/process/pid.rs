//! The runtime is the sole owner. Gaps are intentional, even on launch failure.
use crate::{KernelError, Result};

#[derive(Default)]
pub(crate) struct PidAllocator {
    last: i64,
}

impl PidAllocator {
    pub fn allocate(&mut self) -> Result<i64> {
        self.last = self
            .last
            .checked_add(1)
            .ok_or_else(|| KernelError::runtime("Logical PID space exhausted"))?;
        Ok(self.last)
    }
}

#[test]
fn grows_past_display_width_and_never_wraps() {
    let mut pids = PidAllocator::default();
    for n in 1..=100_003 {
        assert_eq!(pids.allocate().unwrap(), n);
    }
    pids.last = i64::MAX;
    assert!(pids.allocate().is_err());
    assert_eq!(pids.last, i64::MAX);
}
