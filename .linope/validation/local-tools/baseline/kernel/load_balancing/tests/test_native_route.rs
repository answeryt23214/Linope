use crate::{
    Object, Result,
    calculate::measure,
    communication::channel::Channel,
    load_balancing::{
        hints::{Seat, one_resource},
        inflight::InflightLimit,
        pick, process_scale,
        relieve::relieve,
    },
    scheduler::route::{RouteRequest, RoutingStore, route},
    thread::ThreadTable,
};
use serde_json::{Value, json};
fn seat(pid: &str) -> Seat {
    Seat {
        process_id: pid.into(),
        resource_id: "same".into(),
        capability_id: "tool".into(),
        kind: "tool".into(),
        identity: Object::new(),
        pending: 0,
        claimed: 0,
        limits: Object::new(),
        capacity: 1,
        occupied: 0,
        window: None,
        share_mode: "shared".into(),
        handle: "handle".into(),
        rtt_ms: 0,
    }
}
#[test]
fn picks_and_scaling_respect_capacity_budget_sharing_and_service_protection() {
    let a = seat("a");
    let mut b = seat("b");
    b.claimed = 1;
    assert_eq!(
        pick::choose(&[a.clone(), b.clone()]).unwrap().process_id,
        "a"
    );
    let mut full = a.clone();
    full.occupied = 11;
    full.window = Some(10);
    assert!(pick::choose(&[full]).is_none());
    let mut other = b.clone();
    other.resource_id = "other".into();
    assert!(one_resource(vec![a.clone(), other]).is_err());
    let mut stopped = Vec::new();
    assert_eq!(
        process_scale::close_idle(
            &[a, seat("b"), seat("c")],
            1,
            "a",
            |pid| pid == "b",
            |pid| {
                stopped.push(pid.to_owned());
                Ok(())
            }
        )
        .unwrap(),
        vec!["c"]
    );
    assert_eq!(stopped, vec!["c"]);
    assert!(process_scale::open_peer(&mut || Ok("new".into()), 2, 2).is_err());
}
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
#[derive(Default)]
struct Store {
    seats: Vec<Seat>,
    sharing: bool,
    reserved: bool,
    stopped: Vec<String>,
}
impl RoutingStore for Store {
    fn seats(&self, _: &str, _: &Object) -> Result<Vec<Seat>> {
        Ok(self.seats.clone())
    }
    fn shares_capability(&self, _: &str) -> bool {
        self.sharing
    }
    fn services_for_process(&self, _: &str) -> bool {
        false
    }
    fn set_desired(&mut self, pid: &str, _: &str) -> Result<()> {
        self.stopped.push(pid.into());
        Ok(())
    }
    fn lookup_request(&self, _: &str) -> Option<Value> {
        self.reserved.then(|| json!({"status":"reserved"}))
    }
    fn place_request(&mut self, _: &str, _: &str) -> Result<bool> {
        Ok(self.reserved)
    }
}
#[derive(Default)]
struct Pipe {
    sent: Vec<(String, Value)>,
}
impl Channel for Pipe {
    fn send(&mut self, to: &str, value: Value, _: &str) -> Result<String> {
        self.sent.push((to.into(), value));
        Ok("sent".into())
    }
    fn receive(&mut self, _: &str, _: u64) -> Result<Vec<Value>> {
        Ok(vec![])
    }
    fn close(&mut self) -> Result<()> {
        Ok(())
    }
}
#[test]
fn route_requires_a_channel_and_valid_reservation_before_delivery() {
    let identity = Object::new();
    let mut store = Store::default();
    let request = |body| RouteRequest {
        kind: "tool",
        identity: &identity,
        body,
        capability: "tool",
        thread_safe: false,
        max_processes: 2,
        max_threads: 1,
        sender: "sender",
    };
    let mut opened = 0;
    let mut opener = || {
        opened += 1;
        Ok("new".into())
    };
    assert!(route(&mut store, request(Value::Null), &mut opener, None).is_err());
    let mut pipe = Pipe::default();
    assert!(
        route(
            &mut store,
            request(json!({"lane":"scheduled"})),
            &mut opener,
            Some(&mut pipe)
        )
        .is_err()
    );
    assert_eq!(
        route(
            &mut store,
            request(json!({"content":"x"})),
            &mut opener,
            Some(&mut pipe)
        )
        .unwrap(),
        "sent"
    );
    assert_eq!(pipe.sent[0].0, "new");
    store.reserved = true;
    assert_eq!(
        route(
            &mut store,
            request(json!({"lane":"scheduled","request_id":"reservation"})),
            &mut opener,
            Some(&mut pipe)
        )
        .unwrap(),
        "reservation"
    );
    assert_eq!(pipe.sent.len(), 1);
    assert_eq!(opened, 2);
}
