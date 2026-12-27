use super::book::Book;
use crate::communication::events::CollectingEventSink;
use crate::thread::ThreadTable;
use serde_json::json;
use std::sync::Arc;

#[test]
fn free_core_takes_queue_head_and_waiter_returns_to_tail() {
    let mut book = Book::default();
    for id in ["41", "42", "41.t1"] {
        book.admit(id);
    }
    assert_eq!(book.grant(0, None).as_deref(), Some("41"));
    assert_eq!(book.grant(1, None).as_deref(), Some("42"));
    assert_eq!(book.grant(0, None), None);
    book.begin_wait("42");
    assert_eq!(book.grant(1, None).as_deref(), Some("41.t1"));
    book.finish_wait("42");
    assert_eq!(book.ready_keys(), ["42"]);
    book.finish("41");
    assert_eq!(book.grant(0, None).as_deref(), Some("42"));
    assert_eq!(book.core_for("41.t1"), Some(1));
}

#[test]
fn duplicate_admission_does_not_duplicate_a_task() {
    let mut book = Book::default();
    book.admit("41");
    book.admit("42");
    book.admit("41");
    assert_eq!(book.ready_keys(), ["42", "41"]);
    assert_eq!(book.grant(0, Some("unknown")), None);
    book.finish("41");
    assert!(!book.known("41"));
}

#[test]
fn tasks_share_a_group_but_keep_their_own_registers_and_events() {
    let sink = Arc::new(CollectingEventSink::default());
    let mut table = ThreadTable::with_sink(41, sink.clone());
    table.note_arrival("first");
    table.first_mut().move_to(
        "using_model",
        json!({"command":"model run -- full body"})
            .as_object()
            .unwrap()
            .clone(),
    );
    assert_eq!(table.open(None, Default::default(), "wait_tool").id, "41.2");
    assert_eq!(
        table
            .open_turn(json!({"question":"second"}).as_object().unwrap().clone())
            .id,
        "41.t1"
    );
    assert_eq!(table.first().registers["question"], "first");
    assert_eq!(table.get("41.t1").unwrap().registers["question"], "second");
    assert!(table.threads().iter().all(|task| task.tgid == 41));
    let model_event = sink
        .events()
        .into_iter()
        .find(|event| event.data["pc"] == "using_model")
        .unwrap();
    assert_eq!(
        model_event.data["registers"]["command"],
        "让模型看当前这句话"
    );
    assert_eq!(table.first().registers["command"], "model run -- full body");
    table
        .first_mut()
        .land(json!("ok"), "done", Default::default());
    assert_eq!(table.first().registers["error"], "");
}
