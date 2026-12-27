use crate::{
    process::{
        process_creat::instances,
        process_manager::liveness,
        resource_record::{ProcessResourceBook, ProcessResourceRecord, RecordStatus},
    },
    test_support::Temp,
};
use serde_json::json;
#[test]
fn records_reopen_strictly_and_reaping_detects_a_reused_identity() {
    let temp = Temp::new();
    let path = temp.0.join("processes.json");
    let mut book = ProcessResourceBook::new(Some(path.clone())).unwrap();
    let pid = std::process::id() as i64;
    book.open(pid, "peer").unwrap();
    assert!(book.open(pid, "peer").is_err());
    book.attach(pid, vec![], vec![], Default::default())
        .unwrap();
    let started = liveness::process_identity(pid);
    assert!(!started.is_empty());
    assert!(liveness::process_matches(pid, &started));
    assert!(!liveness::process_matches(pid, "wrong creation identity"));
    book.note_os(pid, "wrong creation identity".into()).unwrap();
    liveness::reap_dead(&mut book).unwrap();
    assert_eq!(book.records[&pid].status, RecordStatus::Closed);
    book.open(pid, "new peer").unwrap();
    assert_eq!(
        ProcessResourceBook::new(Some(path)).unwrap().records[&pid].capability_id,
        "new peer"
    );
    let invalid = json!({"pid":9,"capability_id":"c","status":"ready","claims":[],"leases":[],"room":{},"started":"","reply":"must not be persisted"});
    assert!(serde_json::from_value::<ProcessResourceRecord>(invalid).is_err());
}
#[test]
fn declarations_require_an_explicit_host() {
    let temp = Temp::new();
    let error = instances::described(&temp.0, "native", &[]).unwrap_err();
    assert_eq!(error.code, "CapabilityNotConnected");
}
#[test]
fn receipt_waits_are_quiet_until_the_result_arrives() {
    use crate::process::process_manager::client::Receipt;
    let receipt = Receipt::new("request".into(), 7);
    assert!(!receipt.ready());
    assert_eq!(
        receipt
            .wait(std::time::Duration::from_millis(1))
            .unwrap_err()
            .code,
        "TimeoutError"
    );
    let producer = receipt.clone();
    let worker = std::thread::spawn(move || producer.complete(Ok(json!("result"))));
    assert_eq!(
        receipt.wait(std::time::Duration::from_secs(1)).unwrap(),
        "result"
    );
    worker.join().unwrap();
    assert!(receipt.ready());
}

#[test]
fn logical_pid_is_never_checked_as_a_host_process_id() {
    let mut book = ProcessResourceBook::new(None).unwrap();
    book.open_instance(1, "live", "current", "current-1", 1)
        .unwrap();
    book.attach(1, vec![], vec![], Default::default()).unwrap();
    book.note_os(1, "unrelated host id".into()).unwrap();
    liveness::reap_dead(&mut book).unwrap();
    assert_eq!(book.records[&1].status, RecordStatus::Ready);
}
