use super::{hints::Seat, pick::load_key};
use crate::{KernelError, Result};
pub fn open_peer(
    opener: &mut dyn FnMut() -> Result<String>,
    current: usize,
    ceiling: usize,
) -> Result<String> {
    if ceiling < 1 {
        return Err(KernelError::value("Process limit must be at least 1"));
    }
    if current >= ceiling {
        return Err(KernelError::value("Process count is already at the limit"));
    }
    opener()
}
pub fn close_idle(
    found: &[Seat],
    floor: usize,
    keep: &str,
    mut protected: impl FnMut(&str) -> bool,
    mut stop: impl FnMut(&str) -> Result<()>,
) -> Result<Vec<String>> {
    let mut idle: Vec<_> = found
        .iter()
        .filter(|s| s.process_id != keep && s.pending == 0 && s.claimed == 0)
        .collect();
    idle.sort_by(|a, b| load_key(b).cmp(&load_key(a)));
    let mut left = found.len().saturating_sub(floor);
    let mut closed = Vec::new();
    for seat in idle {
        if left == 0 {
            break;
        }
        if protected(&seat.process_id) {
            continue;
        }
        stop(&seat.process_id)?;
        closed.push(seat.process_id.clone());
        left -= 1;
    }
    Ok(closed)
}
