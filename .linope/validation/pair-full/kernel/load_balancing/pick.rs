use super::hints::Seat;
use rand::{Rng, seq::SliceRandom};
pub fn load_key(seat: &Seat) -> (usize, usize, u64, &str) {
    (seat.claimed, seat.pending, seat.rtt_ms, &seat.process_id)
}
pub fn choose_with<'a, R: Rng + ?Sized>(candidates: &'a [Seat], rng: &mut R) -> Option<&'a Seat> {
    let available: Vec<_> = candidates.iter().filter(|s| s.has_room()).collect();
    if available.len() <= 2 {
        return available.into_iter().min_by_key(|s| load_key(s));
    }
    let pair: Vec<_> = available.choose_multiple(rng, 2).copied().collect();
    pair.into_iter().min_by_key(|s| load_key(s))
}
pub fn choose(candidates: &[Seat]) -> Option<&Seat> {
    choose_with(candidates, &mut rand::thread_rng())
}
