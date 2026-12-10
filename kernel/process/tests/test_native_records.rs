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
fn catalog_errors_and_explicit_commands_do_not_depend_on_an_interpreter() {
    let temp = Temp::new();
    std::fs::create_dir_all(temp.0.join("capability")).unwrap();
    std::fs::write(temp.0.join("capability/programs.json"),json!({"native":{"argv":["custom-runtime","some-file"],"resources":[],"settings":{"limit":1},"changes":["limit"]}}).to_string()).unwrap();
    let (declaration, definition) =
        instances::described(&temp.0, "native", &[("limit".into(), "2".into())]).unwrap();
    assert_eq!(definition.argv, vec!["custom-runtime", "some-file"]);
    assert_eq!(declaration.settings["limit"], 2);
    assert_eq!(
        instances::described(&temp.0, "missing", &[])
            .err()
            .unwrap()
            .code,
        "KeyError"
    );
    assert!(instances::described(&temp.0, "native", &[("unknown".into(), "x".into())]).is_err());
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
