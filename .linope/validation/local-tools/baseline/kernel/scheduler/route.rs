use crate::{
    KernelError, Object, Result,
    communication::channel::Channel,
    load_balancing::{
        hints::{Seat, one_resource},
        pick::{choose, load_key},
        process_scale::open_peer,
    },
};
use serde_json::Value;
pub trait RoutingStore {
    fn seats(&self, kind: &str, identity: &Object) -> Result<Vec<Seat>>;
    fn shares_capability(&self, capability: &str) -> bool;
    fn services_for_process(&self, pid: &str) -> bool;
    fn set_desired(&mut self, pid: &str, desired: &str) -> Result<()>;
    fn lookup_request(&self, id: &str) -> Option<Value>;
    fn place_request(&mut self, id: &str, pid: &str) -> Result<bool>;
}
pub struct RouteRequest<'a> {
    pub kind: &'a str,
    pub identity: &'a Object,
    pub body: Value,
    pub capability: &'a str,
    pub thread_safe: bool,
    pub max_processes: usize,
    pub max_threads: usize,
    pub sender: &'a str,
}
/// Pick only within an authorized resource. A busy serial instance cannot
/// accept another task. Expansion is separate from the logical ready queue.
pub fn available_peer(found: Vec<Seat>) -> Result<Option<String>> {
    Ok(choose(&one_resource(found)?).map(|seat| seat.process_id.clone()))
}

pub fn route(
    store: &mut dyn RoutingStore,
    request: RouteRequest<'_>,
    opener: &mut dyn FnMut() -> Result<String>,
    channel: Option<&mut dyn Channel>,
) -> Result<String> {
    let channel = channel.ok_or_else(|| KernelError::value("No channel selected"))?;
    if request.sender.is_empty() {
        return Err(KernelError::permission("The sender is missing"));
    }
    if request.max_processes < 1 {
        return Err(KernelError::value("Process limit must be at least 1"));
    }
    let existing = request.body["request_id"].as_str().unwrap_or("");
    let scheduled = ["lane", "depends_on", "service_key", "start_by"]
        .iter()
        .any(|key| !request.body[*key].is_null() && request.body[*key] != "");
    if scheduled
        && (existing.is_empty()
            || store
                .lookup_request(existing)
                .is_none_or(|r| r["status"] != "reserved"))
    {
        return Err(KernelError::runtime(if existing.is_empty() {
            "Nothing is reserved; cannot place"
        } else {
            "The reservation is gone; cannot place"
        }));
    }
    let found = one_resource(store.seats(request.kind, request.identity)?)?;
    let pid = if let Some(chosen) = choose(&found) {
        chosen.process_id.clone()
    } else if found.is_empty() {
        open_peer(opener, 0, request.max_processes)?
    } else {
        let host = found.iter().min_by_key(|s| load_key(s)).unwrap();
        if request.thread_safe && !host.budget_full() && host.capacity < request.max_threads {
            host.process_id.clone()
        } else {
            if !store.shares_capability(request.capability) {
                return Err(KernelError::value(
                    "Sharing was not named; cannot open another copy to split the load",
                ));
            }
            open_peer(opener, found.len(), request.max_processes)?
        }
    };
    let mut idle: Vec<_> = found
        .iter()
        .filter(|s| s.process_id != pid && s.pending == 0 && s.claimed == 0)
        .collect();
    idle.sort_by(|a, b| load_key(b).cmp(&load_key(a)));
    let mut count = found.len().saturating_sub(1);
    for seat in idle {
        if count == 0 {
            break;
        }
        if store.services_for_process(&seat.process_id) {
            continue;
        }
        store.set_desired(&seat.process_id, "stop")?;
        count -= 1;
    }
    if !existing.is_empty() {
        if !store.place_request(existing, &pid)? {
            return Err(KernelError::runtime(
                "The reservation is gone; cannot place",
            ));
        }
        return Ok(existing.into());
    }
    channel.send(&pid, request.body, request.sender)
}
