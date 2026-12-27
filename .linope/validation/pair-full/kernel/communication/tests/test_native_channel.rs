use crate::{
    communication::{channel::*, page::*},
    process::declaration::ProcessDeclaration,
    resource::{compile::compile_declaration, pool::ResourcePool},
    test_support::Temp,
};
use serde_json::{Value, json};
#[test]
fn memory_channel_reads_all_rows_after_a_sequence_and_preserves_address_strings() {
    let mut pool = ResourcePool::default();
    let declaration: ProcessDeclaration = serde_json::from_value(
        json!({"capability":"peer","resources":[{"kind":"memory","identity":{"scope":"chat"}}]}),
    )
    .unwrap();
    let compiled = compile_declaration(&declaration, 7, &[], &pool.registry).unwrap();
    pool.bind(7, "peer", &compiled).unwrap();
    let mut channel = MemoryChannel { pool: &mut pool };
    assert_eq!(
        channel
            .send("7", json!({"kind":"user","content":"one"}), "7")
            .unwrap(),
        "1"
    );
    channel
        .send("7", json!({"kind":"model","content":"two"}), "7")
        .unwrap();
    let rows = channel.receive("7", 1).unwrap();
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0]["content"], "two");
    assert_eq!(rows[0]["address"], "message/1");
    assert!(channel.send("missing", Value::Null, "").is_err());
    assert!(deliver(None, "7", Value::Null, "").is_err());
    assert!(publish(None, "topic", Value::Null, "").is_err());
    channel.close().unwrap();
}
#[test]
fn command_offers_only_advertise_explicit_catalog_schemas() {
    let offers = catalog_offers(
        &["tools.read".into(), "not-a-schema".into()],
        &json!({"tools.read":{"schemas":[{"parameters":{"required":["file"]}}]},"not-a-schema":{}}),
        &Default::default(),
    );
    assert_eq!(offers.len(), 1);
    assert_eq!(offers[0].method(), "process.launch");
    assert_eq!(offers[0].pointer(), "tools.read");
    assert!(looks_like_command("process start tools.read"));
    let (kind, body) = read_model_reply("process start tools.read", &offers);
    assert_eq!(kind, "answer");
    assert_eq!(body, json!("process start tools.read"));
    assert!(!looks_like_command("ordinary answer"));
    assert_eq!(
        pointer_payload("{\"pointer\":\"show 7\"}").unwrap()["pointer"],
        "show 7"
    );
    assert!(pointer_payload("prose").is_none());
}

#[test]
fn services_validate_all_members_before_writing_and_select_monotonic_ids() {
    let temp = Temp::new();
    let book = crate::services::collection::ServiceBook {
        path: temp.0.join("services.json"),
    };
    assert!(book.add(vec![1, 1]).is_err());
    assert!(!book.path.exists());
    assert!(book.add(vec![0]).is_err());
    assert_eq!(book.add(vec![9, 7]).unwrap().service_id, 1);
    assert_eq!(book.add(vec![8]).unwrap().service_id, 2);
    assert_eq!(book.get(1).unwrap().unwrap().pids, vec![9, 7]);
    assert!(book.contains(7).unwrap());
    assert!(book.get(99).unwrap().is_none());
}
