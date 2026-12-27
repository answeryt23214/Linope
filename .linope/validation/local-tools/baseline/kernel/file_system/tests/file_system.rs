use crate::{
    communication::identity::Identity,
    file_system::{
        mailbox::{self, Polled},
        message::{FileMessage, decode_message},
    },
    runtime::KernelRuntime,
    test_support::Temp,
};
use serde_json::json;
use std::fs;

fn ready(temp: &Temp) -> KernelRuntime {
    let mut kernel = KernelRuntime::open(temp.0.clone(), temp.0.clone()).unwrap();
    kernel.policies.sandbox_available = true;
    let mut policy = kernel.policies.ceiling.clone();
    policy.id = "sandbox".into();
    kernel.policies.install(policy).unwrap();
    kernel
}

fn launch(kernel: &mut KernelRuntime, capability: &str) -> serde_json::Value {
    kernel
        .launch_record(&json!({
            "capability": capability,
            "resources": [{"kind":"tool","alias":"tools","identity":{"id":"beta"},"operations":["call"]},{
                "kind": "memory",
                "alias": "notes",
                "identity": {"scope": capability},
                "operations": ["read", "append"]
            }]
        }))
        .unwrap()
}

fn hello(kernel: &mut KernelRuntime, credential: &str, client_key: &str) -> serde_json::Value {
    let message = FileMessage::request(
        json!(1),
        "hello",
        json!({
            "protocol": 2,
            "role": "capability",
            "credential": credential,
            "client_key": client_key,
            "pid": 424242
        }),
    );
    mailbox::post(
        &mailbox::ingress_dir(&kernel.fs_root, &kernel.epoch),
        &message,
    )
    .unwrap();
    assert!(kernel.pump().unwrap());
    let replies = mailbox::replies_dir(&kernel.fs_root, &kernel.epoch, client_key);
    let Polled::Message(name, reply) = mailbox::poll(&replies).unwrap().remove(0) else {
        panic!("missing hello reply");
    };
    mailbox::consume(&replies, &name).unwrap();
    reply.result.unwrap()
}

#[test]
fn temporary_files_are_not_consumed_and_damage_is_explicit() {
    let temp = Temp::new();
    let dir = temp.0.join("box");
    fs::create_dir_all(&dir).unwrap();
    fs::write(dir.join("pending.json.tmp"), b"{\"jsonrpc\":\"2.0\"}").unwrap();
    assert!(mailbox::poll(&dir).unwrap().is_empty());
    fs::write(dir.join("bad.json"), b"{").unwrap();
    let err = decode_message("{").unwrap_err();
    assert!(err.message.contains("Damaged"));
    let polled = mailbox::poll(&dir).unwrap();
    assert!(matches!(polled[0], Polled::Damaged(_, _)));
    assert!(!dir.join("bad.json").is_file());
}

#[test]
fn a_message_larger_than_the_old_limit_round_trips() {
    let temp = Temp::new();
    let dir = temp.0.join("box");
    let body = "x".repeat(1024 * 1024 + 32);
    let message = FileMessage::request(json!(1), "kernel.ping", json!({"body": body}));
    let name = mailbox::post(&dir, &message).unwrap();
    let Polled::Message(_, read) = mailbox::poll(&dir).unwrap().remove(0) else {
        panic!("missing message");
    };
    assert_eq!(read.params["body"].as_str().unwrap().len(), body.len());
    assert!(name.ends_with(".json"));
}

#[test]
fn the_business_queue_is_bounded_and_cancel_still_enters() {
    let temp = Temp::new();
    let dir = temp.0.join("box");
    for index in 0..mailbox::BUSINESS_QUEUE {
        mailbox::post(&dir, &FileMessage::request(json!(index), "tool", json!({}))).unwrap();
    }
    assert!(mailbox::post(&dir, &FileMessage::request(json!(99), "tool", json!({}))).is_err());
    mailbox::post(
        &dir,
        &FileMessage::request(json!(100), "kernel.cancel", json!({"request_id": "r"})),
    )
    .unwrap();
}

#[test]
fn hello_binds_the_issued_credential_and_ignores_a_claimed_pid() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let launched = launch(&mut kernel, "peer");
    let bound = hello(
        &mut kernel,
        launched["credential"].as_str().unwrap(),
        "peerkey",
    );
    assert_eq!(
        bound["pid"].as_i64().unwrap(),
        launched["pid"].as_i64().unwrap()
    );
    assert_ne!(bound["pid"].as_i64().unwrap(), 424242);
    assert!(
        !mailbox::boot_path(
            &kernel.fs_root,
            &kernel.epoch,
            launched["credential"].as_str().unwrap()
        )
        .is_file()
    );
    let plugin = Identity {
        connection_id: String::new(),
        role: "plugin".into(),
        instance_id: bound["instance_id"].as_str().unwrap().into(),
        pid: bound["pid"].as_i64().unwrap(),
        generation: bound["generation"].as_u64().unwrap(),
        epoch: kernel.epoch.clone(),
    };
    let token = kernel.issue_credential(plugin);
    let rejected = FileMessage::request(
        json!(3),
        "hello",
        json!({"protocol": 2, "role": "plugin", "credential": token, "client_key": "plug"}),
    );
    mailbox::post(
        &mailbox::ingress_dir(&kernel.fs_root, &kernel.epoch),
        &rejected,
    )
    .unwrap();
    kernel.pump().unwrap();
    let plugin_identity = kernel.hello(&FileMessage::request(
        json!(4),
        "hello",
        json!({"protocol": 1, "role": "plugin", "credential": "missing"}),
    ));
    let Err(plugin_identity) = plugin_identity else {
        panic!("old protocol must be rejected");
    };
    assert!(
        plugin_identity.message.contains("protocol")
            || plugin_identity.message.contains("credential")
    );
}

#[test]
fn a_calls_b_and_a_second_request_keeps_the_task() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let first = launch(&mut kernel, "alpha");
    let second = launch(&mut kernel, "beta");
    let a = hello(&mut kernel, first["credential"].as_str().unwrap(), "akey");
    let b = hello(&mut kernel, second["credential"].as_str().unwrap(), "bkey");
    let a_id = a["connection_id"].as_str().unwrap();
    let b_id = b["connection_id"].as_str().unwrap();
    let caller = Identity {
        connection_id: a_id.into(),
        role: "capability".into(),
        instance_id: first["instance_id"].as_str().unwrap().into(),
        pid: first["pid"].as_i64().unwrap(),
        generation: a["generation"].as_u64().unwrap(),
        epoch: kernel.epoch.clone(),
    };
    assert!(
        kernel
            .dispatch(
                &caller,
                &FileMessage::request(
                    json!(7),
                    "broker.call",
                    json!({"target": second["instance_id"]})
                )
            )
            .is_err()
    );
    kernel.begin_broker(&caller, &json!({"target": second["instance_id"], "method": "tool", "request_id": "req_A1", "params": {"text": "ping"}}), Some(json!(7))).unwrap();
    let incoming = mailbox::poll(&mailbox::session_dir(
        &kernel.fs_root,
        &kernel.epoch,
        b_id,
        false,
    ))
    .unwrap();
    let Polled::Message(name, request) = &incoming[0] else {
        panic!("b did not receive the call");
    };
    let child = request.request_id.clone();
    mailbox::consume(
        &mailbox::session_dir(&kernel.fs_root, &kernel.epoch, b_id, false),
        name,
    )
    .unwrap();
    let mut response = FileMessage::success(request.id.clone(), json!({"text": "pong"}));
    response.request_id = child.clone();
    mailbox::post(
        &mailbox::session_dir(&kernel.fs_root, &kernel.epoch, b_id, true),
        &response,
    )
    .unwrap();
    kernel.pump().unwrap();
    let done = mailbox::poll(&mailbox::session_dir(
        &kernel.fs_root,
        &kernel.epoch,
        a_id,
        false,
    ))
    .unwrap();
    let Polled::Message(_, reply) = &done[0] else {
        panic!("a did not receive the result");
    };
    assert_eq!(
        reply
            .result
            .as_ref()
            .and_then(|value| value["result"]["text"].as_str()),
        Some("pong")
    );
    assert_eq!(reply.result.as_ref().unwrap()["request_id"], "req_A1");
    let again = kernel.begin_broker(&caller, &json!({"target": second["instance_id"], "method": "tool", "request_id": "req_A1", "params": {"text": "ping"}}), Some(json!(8))).unwrap();
    assert_eq!(again["result"]["text"], "pong");
    assert!(mailbox::records_dir(&kernel.fs_root).is_dir());
    let record_count = walk_json(&mailbox::records_dir(&kernel.fs_root));
    assert!(record_count > 0);
    mailbox::consume(
        &mailbox::session_dir(&kernel.fs_root, &kernel.epoch, a_id, false),
        "missing.json",
    )
    .unwrap();
    assert_eq!(
        walk_json(&mailbox::records_dir(&kernel.fs_root)),
        record_count
    );
    let admin = Identity {
        connection_id: "admin".into(),
        role: "admin".into(),
        instance_id: "kernel".into(),
        pid: 0,
        generation: 0,
        epoch: kernel.epoch.clone(),
    };
    let found = kernel
        .dispatch(
            &admin,
            &FileMessage::request(json!(9), "context.search", json!({"pid": second["pid"]})),
        )
        .unwrap();
    let text = found.to_string();
    assert!(text.contains(&child));
    let caller = Identity {
        connection_id: a_id.into(),
        role: "capability".into(),
        instance_id: first["instance_id"].as_str().unwrap().into(),
        pid: first["pid"].as_i64().unwrap(),
        generation: first["generation"].as_u64().unwrap(),
        epoch: kernel.epoch.clone(),
    };
    assert!(
        kernel
            .dispatch(
                &caller,
                &FileMessage::request(json!(10), "context.search", json!({"pid": second["pid"]}),),
            )
            .is_err()
    );
    assert!(
        kernel
            .instances
            .contains_key(second["instance_id"].as_str().unwrap())
    );
}

#[test]
fn restarted_history_keeps_instances_apart() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let launched = launch(&mut kernel, "alpha");
    hello(
        &mut kernel,
        launched["credential"].as_str().unwrap(),
        "once",
    );
    let pid = launched["pid"].as_i64().unwrap();
    let instance = launched["instance_id"].as_str().unwrap();
    kernel
        .index
        .upsert(crate::file_system::index::IndexedRequest {
            pid,
            instance_id: "older".into(),
            kernel_epoch: "previous".into(),
            task_ids: vec![pid.to_string()],
            request_id: "old".into(),
            status: "completed".into(),
            archive: "abc".into(),
            caller: None,
            reads: Vec::new(),
            calls: Vec::new(),
            order: 0,
            started_at: None,
            dispatched_at: None,
            finished_at: None,
            wait_ms: None,
            rtt_ms: None,
            duration_ms: None,
            input_record_id: None,
            output_record_id: None,
            root_request_id: String::new(),
            reply_status: String::new(),
            business_status: String::new(),
            reused: false,
            user_wait_ended: false,
        });
    kernel.index.save().unwrap();
    let current = kernel
        .index
        .search(&kernel.epoch, pid, None, None, None, false);
    assert!(current.iter().all(|item| item.instance_id != "older"));
    let history = kernel
        .index
        .search(&kernel.epoch, pid, None, None, None, true);
    assert!(history.iter().any(|item| item.instance_id == "older"));
    let exact = kernel
        .index
        .search(&kernel.epoch, pid, Some("older"), None, None, false);
    assert!(exact.is_empty());
    let explicit_history = kernel
        .index
        .search(&kernel.epoch, pid, Some("older"), None, None, true);
    assert_eq!(explicit_history.len(), 1);
    assert_ne!(explicit_history[0].instance_id, instance);
}

fn walk_json(dir: &std::path::Path) -> usize {
    if !dir.is_dir() {
        return 0;
    }
    let mut count = 0;
    for entry in fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            count += walk_json(&path);
        } else if path.extension().is_some_and(|ext| ext == "json") {
            count += 1;
        }
    }
    count
}

#[test]
fn a_pending_record_is_committed_on_recovery_without_running_the_action() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let mut message = FileMessage::request(
        json!("r1"),
        "context.read",
        json!({"selector": "message/0-1"}),
    );
    message.instance_id = "alpha".into();
    message.request_id = "req".into();
    let record = crate::file_system::context::StoredRecord {
        id: "rec_test".into(),
        relative: crate::file_system::context::record_relative("alpha", "req", "rec_test"),
        message,
        producer: crate::file_system::message::Provenance {
            kind: "kernel".into(),
            capability: "kernel".into(),
            instance_id: "alpha".into(),
            pid: 1,
            request_id: "req".into(),
            revision: String::new(),
            policy: "allow".into(),
        },
        depends_on: Vec::new(),
        status: "pending".into(),
        revision: String::new(),
    };
    crate::file_system::context::write_stored(&kernel.fs_root, &record).unwrap();
    let marker = temp.0.join("action-ran");
    kernel.recover_archives().unwrap();
    assert!(!marker.exists());
    let stored = crate::file_system::context::read_stored(
        &mailbox::records_dir(&kernel.fs_root).join(&record.relative),
    )
    .unwrap();
    assert_eq!(stored.status, "committed");
    assert!(!stored.revision.is_empty());
    assert_eq!(stored.message.method.as_deref(), Some("context.read"));
}

#[test]
fn completed_calls_keep_timing_and_record_ids_and_old_rows_still_load() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let first = launch(&mut kernel, "alpha");
    let second = launch(&mut kernel, "beta");
    let a = hello(
        &mut kernel,
        first["credential"].as_str().unwrap(),
        "clock-a",
    );
    let b = hello(
        &mut kernel,
        second["credential"].as_str().unwrap(),
        "clock-b",
    );
    let a_id = a["connection_id"].as_str().unwrap();
    let b_id = b["connection_id"].as_str().unwrap();
    let caller = Identity {
        connection_id: a_id.into(),
        role: "capability".into(),
        instance_id: first["instance_id"].as_str().unwrap().into(),
        pid: first["pid"].as_i64().unwrap(),
        generation: first["generation"].as_u64().unwrap(),
        epoch: kernel.epoch.clone(),
    };
    kernel
        .begin_broker(
            &caller,
            &json!({"target": second["instance_id"], "method": "tool", "request_id": "req_clock", "params": {"text": "ping"}}),
            Some(json!(7)),
        )
        .unwrap();
    let incoming = mailbox::poll(&mailbox::session_dir(
        &kernel.fs_root,
        &kernel.epoch,
        b_id,
        false,
    ))
    .unwrap();
    let Polled::Message(name, request) = &incoming[0] else {
        panic!("b did not receive the call");
    };
    let child = request.request_id.clone();
    mailbox::consume(
        &mailbox::session_dir(&kernel.fs_root, &kernel.epoch, b_id, false),
        name,
    )
    .unwrap();
    let mut response = FileMessage::success(
        request.id.clone(),
        json!({"ok": false, "error": "读取失败"}),
    );
    response.request_id = child.clone();
    mailbox::post(
        &mailbox::session_dir(&kernel.fs_root, &kernel.epoch, b_id, true),
        &response,
    )
    .unwrap();
    kernel.pump().unwrap();
    let rows = kernel.index.find_request(&kernel.epoch, "req_clock", false);
    assert!(!rows.is_empty());
    let parent = rows
        .iter()
        .find(|row| row.request_id == "req_clock")
        .expect("parent request");
    assert!(parent.started_at.is_some());
    assert!(parent.duration_ms.is_some());
    assert_eq!(parent.reply_status, "received");
    assert_eq!(parent.business_status, "failed");
    assert!(
        parent
            .input_record_id
            .as_deref()
            .unwrap_or("")
            .starts_with("rec_")
    );
    let child_row = kernel
        .index
        .requests
        .iter()
        .find(|row| row.request_id == child)
        .expect("child request");
    assert!(
        child_row
            .output_record_id
            .as_deref()
            .unwrap_or("")
            .starts_with("rec_")
    );
    let legacy = serde_json::from_value::<crate::file_system::index::IndexedRequest>(json!({
        "pid": 1,
        "instance_id": "old",
        "kernel_epoch": "previous",
        "task_ids": ["1"],
        "request_id": "legacy",
        "status": "completed",
        "archive": "abc",
        "order": 1
    }))
    .unwrap();
    assert!(legacy.started_at.is_none());
    assert!(legacy.duration_ms.is_none());
}

#[test]
fn diagnostic_search_does_not_archive_query_records() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let admin = Identity {
        connection_id: "admin".into(),
        role: "admin".into(),
        instance_id: "kernel".into(),
        pid: 0,
        generation: 0,
        epoch: kernel.epoch.clone(),
    };
    let before = kernel.index.messages.len();
    let found = kernel
        .dispatch(
            &admin,
            &FileMessage::request(
                json!(1),
                "context.search",
                json!({"view":"diagnostic","limit":10}),
            ),
        )
        .unwrap();
    assert_eq!(found["view"], "diagnostic");
    assert_eq!(kernel.index.messages.len(), before);
    let again = kernel
        .dispatch(
            &admin,
            &FileMessage::request(
                json!(2),
                "context.search",
                json!({"view":"diagnostic","limit":10}),
            ),
        )
        .unwrap();
    assert_eq!(again["view"], "diagnostic");
    assert_eq!(kernel.index.messages.len(), before);
}
