use crate::{
    calculate::measure,
    load_balancing::{inflight::InflightLimit, relieve::relieve},
    thread::ThreadTable,
};
#[test]
fn inflight_samples_stay_within_limits_and_relief_never_uses_context_full_as_a_worker_trigger() {
    assert!(InflightLimit::new(0, 1).is_err());
    let mut limit = InflightLimit::new(1, 8).unwrap();
    for rtt in [0., 1., 1000., 3000., 1.] {
        assert!((1..=8).contains(&limit.sample(rtt, 8)));
    }
    limit.set_maximum(2);
    assert!(limit.current() <= 2);
    let mut table = ThreadTable::new(7);
    let pressure = measure::measure("a", 1, "", 0, "sleeping");
    assert_eq!(relieve(&mut table, &pressure, true), 1);
    let busy = measure::measure("a", 1, "channel", 1, "with");
    assert_eq!(relieve(&mut table, &busy, false), 2);
}
