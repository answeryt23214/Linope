use crate::{KernelError, Object, Result};
use serde::{Deserialize, Serialize};
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Seat {
    pub process_id: String,
    pub resource_id: String,
    pub capability_id: String,
    pub kind: String,
    pub identity: Object,
    pub pending: usize,
    pub claimed: usize,
    pub limits: Object,
    pub capacity: usize,
    pub occupied: usize,
    pub window: Option<usize>,
    pub share_mode: String,
    pub handle: String,
    #[serde(default)]
    pub rtt_ms: u64,
}
impl Seat {
    pub fn budget_full(&self) -> bool {
        self.window.is_some_and(|limit| self.occupied > limit)
    }
    pub fn has_room(&self) -> bool {
        !self.budget_full() && self.claimed < self.capacity
    }
}
pub fn one_resource(found: Vec<Seat>) -> Result<Vec<Seat>> {
    if let Some(first) = found.first()
        && found
            .iter()
            .any(|seat| seat.resource_id != first.resource_id)
    {
        return Err(KernelError::value(
            "These processes do not share one resource and cannot split work",
        ));
    }
    Ok(found)
}
