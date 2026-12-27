use super::liveness::process_matches;
use crate::process::resource_record::ProcessResourceRecord;
pub fn reap_if_dead(record: &ProcessResourceRecord, cleanup: impl FnOnce(i64)) -> bool {
    if !process_matches(record.pid, &record.started) {
        cleanup(record.pid);
        true
    } else {
        false
    }
}
