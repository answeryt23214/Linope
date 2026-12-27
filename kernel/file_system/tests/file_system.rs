use crate::{
    communication::identity::Identity,
    file_system::{
        message::{FileMessage, decode_message},
        paths,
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
    kernel.accept_hello(&message).unwrap()
}
#[test]
fn bad_frames_are_rejected_and_large_utf8_messages_round_trip() {
    assert!(decode_message("{").is_err());
    assert!(decode_message(r#"{"jsonrpc":"1.0"}"#).is_err());
    let message = FileMessage::request(json!(1), "tool", json!({"content":"中".repeat(1024*1024)}));
    assert_eq!(decode_message(&message.encode().unwrap()).unwrap(), message);
    let response = FileMessage::success(Some(json!(2)), serde_json::Value::Null);
    assert_eq!(
        decode_message(&response.encode().unwrap()).unwrap(),
        response
    );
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
    assert!(!kernel.fs_root.join("sessions").exists());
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
    assert_eq!(
        kernel.accept_hello(&rejected).unwrap()["instance_id"],
        bound["instance_id"]
    );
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
    let handle = kernel
        .pool
        .grants_for(caller.pid)
        .unwrap()
        .iter()
        .find(|g| g.kind == "tool")
        .unwrap()
        .handle
        .clone();
    kernel
        .pool
        .bind_tool(caller.pid, &handle, second["instance_id"].as_str().unwrap())
        .unwrap();
    kernel.begin_broker(&caller, &json!({"target": second["instance_id"], "method": "tool", "request_id": "req_A1", "params": {"text": "ping"}}), Some(json!(7))).unwrap();
    let request = kernel.transport.test_replies[b_id].try_recv().unwrap();
    let child = request.request_id.clone();
    let mut response = FileMessage::success(request.id.clone(), json!({"text": "pong"}));
    response.request_id = child.clone();
    kernel.handle_session(b_id, &response).unwrap();
    await_archive(&mut kernel);
    let reply = kernel.transport.test_replies[a_id].try_recv().unwrap();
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
    assert!(paths::records_dir(&kernel.fs_root).is_dir());
    let record_count = walk_json(&paths::records_dir(&kernel.fs_root));
    assert!(record_count > 0);
    assert!(kernel.transport.test_replies[b_id].try_recv().is_err());
    assert_eq!(
        walk_json(&paths::records_dir(&kernel.fs_root)),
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
fn same_pid_does_not_authorize_old_record_ids_selectors_or_http_sessions() {
    let temp = Temp::new();
    let mut k = ready(&temp);
    let old = launch(&mut k, "alpha");
    let who = k
        .hello(&FileMessage::request(
            json!(1),
            "hello",
            json!({"role":"capability","protocol":2,"credential":old["credential"]}),
        ))
        .unwrap();
    let mut message = FileMessage::request(json!("history"), "tool", json!({"text":"private"}));
    let id = k.persist_record(&who, &mut message).unwrap().unwrap();
    await_archive(&mut k);
    let selector = json!({"selector":"message/0"});
    let mut server = crate::hypermedia::http_server::ResourceServer::bind(
        &temp.0,
        "file:resources.json",
        "127.0.0.1",
        0,
    )
    .unwrap();
    k.link_server(&mut server);
    let href = format!("/context/{id}");
    assert_eq!(
        server
            .respond("GET", &href, true, &who.connection_id)
            .unwrap()
            .0,
        200
    );
    assert!(k.context_read(&who, &json!({"record_id":id})).is_ok());
    assert!(
        k.context_read(&who, &json!({"record_id":id,"revision":"unrelated"}))
            .is_err()
    );
    assert!(k.context_read(&who, &selector).is_err());
    k.stop(&k.administrator(), &json!({"instance_id":who.instance_id}))
        .unwrap();
    assert_eq!(
        server
            .respond("GET", &href, true, &who.connection_id)
            .unwrap()
            .0,
        401
    );
    let mut changed = who.clone();
    changed.instance_id = "other-instance".into();
    let read = json!({"record_id":id});
    assert!(k.context_read(&changed, &read).is_err());
    assert!(k.context_read(&changed, &selector).is_err());
    changed.instance_id = who.instance_id;
    changed.epoch = "previous".into();
    assert!(k.context_read(&changed, &read).is_err());
    assert!(k.context_read(&k.administrator(), &read).is_ok());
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
    assert!(kernel.index.messages.iter().any(|row| row.id == "rec_test"));
    await_archive(&mut kernel);
    assert!(!marker.exists());
    let stored = crate::file_system::context::read_stored(
        &paths::records_dir(&kernel.fs_root).join(&record.relative),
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
    let handle = kernel
        .pool
        .grants_for(caller.pid)
        .unwrap()
        .iter()
        .find(|g| g.kind == "tool")
        .unwrap()
        .handle
        .clone();
    kernel
        .pool
        .bind_tool(caller.pid, &handle, second["instance_id"].as_str().unwrap())
        .unwrap();
    kernel
        .begin_broker(
            &caller,
            &json!({"target": second["instance_id"], "method": "tool", "request_id": "req_clock", "params": {"text": "ping"}}),
            Some(json!(7)),
        )
        .unwrap();
    let request = kernel.transport.test_replies[b_id].try_recv().unwrap();
    let child = request.request_id.clone();
    let mut response = FileMessage::success(
        request.id.clone(),
        json!({"ok": false, "error": "读取失败"}),
    );
    response.request_id = child.clone();
    kernel.handle_session(b_id, &response).unwrap();
    await_archive(&mut kernel);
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

fn await_archive(k: &mut KernelRuntime) {
    let until = std::time::Instant::now() + std::time::Duration::from_secs(20);
    while k.archive_jobs.active() || crate::file_system::archive::backlog(&k.index) > 0 {
        k.drain_archives().unwrap();
        assert!(std::time::Instant::now() < until, "archive did not drain");
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
}

#[test]
fn locked_git_does_not_block_reads_and_committed_members_are_not_replayed() {
    use crate::file_system::{archive, context};
    let temp = Temp::new();
    let mut k = ready(&temp);
    k.git.initialize().unwrap();
    let lock = k.git.root.join(".git/index.lock");
    fs::write(&lock, "external lock").unwrap();
    let caller = k.administrator();
    for id in ["rec_one", "rec_one_more"] {
        let mut m = FileMessage::success(Some(json!(id)), json!("x".repeat(10000)));
        k.persist_record(&caller, &mut m).unwrap();
    }
    k.drain_archives().unwrap();
    let until = std::time::Instant::now() + std::time::Duration::from_secs(10);
    while k.archive_jobs.active() {
        k.drain_archives().unwrap();
        assert!(std::time::Instant::now() < until);
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    let before = k.index.messages.clone();
    assert_eq!(archive::backlog(&k.index), 2);
    assert_eq!(fs::read_to_string(&lock).unwrap(), "external lock");
    assert_eq!(
        k.context_read(&caller, &json!({"record_id":before[0].id}))
            .unwrap()["message"]["result"],
        "x".repeat(10000)
    );
    let pending = context::records_to_index(&k.fs_root, &Default::default()).unwrap();
    fs::remove_file(lock).unwrap();
    await_archive(&mut k);
    let rev = k.index.messages[0].revision.clone();
    assert!(!rev.is_empty());
    for (row, previous) in k.index.messages.iter().zip(before) {
        assert_eq!(row.order, previous.order);
        assert_eq!(row.revision, rev);
    }
    let git_root = k.git.root.clone();
    let head = || {
        std::process::Command::new("git")
            .current_dir(&git_root)
            .args(["rev-parse", "HEAD"])
            .output()
            .unwrap()
            .stdout
    };
    let original = head();
    // Recreate a crash after commit but before record/index backfill.
    for record in pending {
        context::write_stored(&k.fs_root, &record).unwrap();
    }
    fs::remove_file(paths::index_path(&k.fs_root)).unwrap();
    drop(k);
    let mut restarted = ready(&temp);
    assert_eq!(restarted.index.messages.len(), 2);
    await_archive(&mut restarted);
    assert!(restarted.index.messages.iter().all(|r| r.revision == rev));
    assert_eq!(original, head());
}

#[test]
fn identical_content_from_two_sources_can_be_read_at_one_revision() {
    use crate::file_system::gateway;
    use crate::scheduler::memory_space::ContextRef;
    let temp = Temp::new();
    let mut k = ready(&temp);
    let caller = k.administrator();
    let mut refs = Vec::new();
    for resource in ["chat_a", "chat_b"] {
        let exec = gateway::execution_for(1, "reader", "task", resource, &k.epoch, None);
        let item = ContextRef {
            resource_id: resource.into(),
            real_record_id: "message/0".into(),
            address: "message/0".into(),
            version: 1,
            pid: 1,
            instance_id: "reader".into(),
            task_id: "task".into(),
            request_id: resource.into(),
            content: "same text".into(),
        };
        let mut context =
            crate::file_system::context::SealedContext::from_execution(&exec, json!(null));
        context.reads.push(item.clone());
        k.lives.insert(("reader".into(), resource.into()), context);
        k.complete_live(&exec, "completed", json!("ok"));
        refs.push(item);
    }
    await_archive(&mut k);
    let rev = k.index.requests[0].archive.clone();
    assert_eq!(rev, k.index.requests[1].archive);
    for item in &refs {
        // Git history remains independently readable after local staging files disappear.
        fs::remove_file(
            paths::live_dir(&k.fs_root, "reader", &item.request_id).join("manifest.json"),
        )
        .unwrap();
        let params = json!({"resource_id":item.resource_id, "real_record_id":item.real_record_id,
            "version":item.version,"revision":rev});
        let got = k.context_read(&caller, &params).unwrap();
        assert_eq!(got["resource_id"], item.resource_id);
        assert_eq!(got["content"], item.content);
    }
    // Old revisions keyed the JSON object by content alone.
    let item = &refs[0];
    let hash = crate::file_system::git_store::GitStore::object_hash(&item.content);
    let path = format!("objects/{hash}.json");
    let legacy = json!({"resource_id":item.resource_id,"real_record_id":item.real_record_id,
        "version":2,"content":item.content});
    fs::write(k.git.root.join(&path), legacy.to_string()).unwrap();
    let git = |args: &[&str]| {
        let out = std::process::Command::new("git")
            .current_dir(&k.git.root)
            .args(args)
            .output()
            .unwrap();
        assert!(out.status.success(), "{:?}", out);
        String::from_utf8(out.stdout).unwrap()
    };
    git(&["add", "--", &path]);
    git(&[
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@localhost",
        "commit",
        "-qm",
        "legacy object",
    ]);
    let mut old = item.clone();
    old.version = 2;
    let head = git(&["rev-parse", "HEAD"]);
    assert_eq!(
        k.git.read_reference(head.trim(), &old).unwrap(),
        legacy.to_string()
    );
}

#[test]
fn published_batch_can_rebuild_catalog_without_dispatching_tools() {
    use crate::file_system::{context, gateway};
    let temp = Temp::new();
    let mut k = ready(&temp);
    let who = k.administrator();
    let exec = gateway::execution_for(1, "reader", "task", "result", &k.epoch, None);
    let mut sealed = context::SealedContext::from_execution(&exec, json!("query"));
    context::finish(&mut sealed, "task", "completed", json!("ok"));
    let mut writes = context::PendingWrites::default();
    writes.requests.push(sealed);
    for n in 0..2 {
        let id = format!("rec_{n}");
        let mut message = FileMessage::success(Some(json!(n)), json!("payload".repeat(1400)));
        message.stamp(&k.epoch, Some(1), "reader", "task", "result");
        let producer = crate::file_system::message::Provenance {
            instance_id: "reader".into(),
            request_id: "result".into(),
            pid: 1,
            ..Default::default()
        };
        writes.records.push(context::StoredRecord {
            id,
            relative: String::new(),
            message,
            producer,
            depends_on: Vec::new(),
            status: "pending".into(),
            revision: String::new(),
        });
    }
    context::publish(&k.fs_root, &mut writes).unwrap();
    assert!(k.index.messages.is_empty());
    k.recover_archives().unwrap();
    assert_eq!(k.index.messages.len(), 2);
    assert_eq!(k.index.requests.len(), 1);
    assert_eq!(
        k.context_read(&who, &json!({"record_id":"rec_1"})).unwrap()["message"]["result"],
        "payload".repeat(1400)
    );
    await_archive(&mut k);
    let rev = k.index.requests[0].archive.clone();
    assert!(k.index.messages.iter().all(|r| r.revision == rev));
    let catalog = paths::index_path(&k.fs_root);
    drop(k);
    fs::remove_file(catalog).unwrap();
    let mut k = ready(&temp);
    await_archive(&mut k);
    assert_eq!(k.index.messages.len(), 2);
    assert_eq!(k.index.requests[0].archive, rev);
    assert!(k.broker.inflight.is_empty());
}

#[test]
fn unavailable_repository_then_a_backlog_larger_than_the_worker_window() {
    use crate::file_system::archive;
    let temp = Temp::new();
    let mut k = ready(&temp);
    let caller = k.administrator();
    fs::write(&k.git.root, "temporarily unavailable").unwrap();
    let mut message = FileMessage::success(Some(json!("first")), json!("one"));
    k.persist_context(&caller, &mut message);
    k.drain_archives().unwrap();
    let until = std::time::Instant::now() + std::time::Duration::from_secs(5);
    while k.archive_jobs.active() {
        k.drain_archives().unwrap();
        assert!(std::time::Instant::now() < until);
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    for n in 0..130 {
        let mut message = FileMessage::success(Some(json!(n)), json!(n));
        k.persist_context(&caller, &mut message);
    }
    while k.archive_jobs.active() {
        k.drain_archives().unwrap();
        std::thread::sleep(std::time::Duration::from_millis(5));
    }
    assert_eq!(archive::backlog(&k.index), 131);
    fs::remove_file(&k.git.root).unwrap();
    await_archive(&mut k);
    assert_eq!(k.index.messages.len(), 131);
    let revisions: std::collections::BTreeSet<_> = k
        .index
        .messages
        .iter()
        .map(|m| m.revision.as_str())
        .collect();
    assert_eq!(revisions.len(), 2);
    assert!(!revisions.contains(""));
}
