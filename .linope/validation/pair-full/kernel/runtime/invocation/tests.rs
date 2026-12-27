use super::routing::{Pending, ToolBinding};
use crate::{
    file_system::{mailbox, message::FileMessage},
    resource::memory::{backends::LocalStore, runtime::MemoryRuntime},
    runtime::{KernelRuntime, LaunchData, Reply, Startup},
    test_support::Temp,
};
use serde_json::{Value, json};
use std::{
    fs,
    time::{Duration, Instant},
};

fn runtime(temp: &Temp) -> KernelRuntime {
    let mut k = KernelRuntime::open(temp.0.clone(), temp.0.clone()).unwrap();
    k.policies.sandbox_available = true;
    let mut policy = k.policies.ceiling.clone();
    policy.id = "sandbox".into();
    k.policies.install(policy).unwrap();
    k
}

fn process(k: &mut KernelRuntime, cap: &str, resources: Value) -> String {
    let v = k
        .launch_record(&json!({"capability":cap,"resources":resources}))
        .unwrap();
    let id = v["instance_id"].as_str().unwrap().to_owned();
    k.hello(&FileMessage::request(
        json!(1),
        "hello",
        json!({"role":"capability","protocol":2,"credential":v["credential"]}),
    ))
    .unwrap();
    k.config.insert(
        id.clone(),
        LaunchData {
            grant_count: resources.as_array().unwrap().len(),
            ..Default::default()
        },
    );
    id
}

fn send(k: &mut KernelRuntime, target: &str, id: &str) -> String {
    let reply = Reply {
        caller: k.administrator(),
        rpc: Some(json!(id)),
        id: id.into(),
    };
    k.deliver(
        &reply,
        k.instances[target].clone(),
        "tool",
        json!("same"),
        "",
        None,
    )
    .unwrap();
    k.broker
        .inflight
        .values()
        .find(|j| j.parent_request_id == id)
        .unwrap()
        .child_request_id
        .clone()
}

#[test]
fn turn_failure_never_caches_success_or_replies_twice() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let storage = temp.0.join("turns");
    k.pool.store.memory = MemoryRuntime::new(Box::new(LocalStore::new(&storage).unwrap()), 4);
    let id = process(
        &mut k,
        "test",
        json!([{"kind":"memory","alias":"memory","identity":{"scope":"chat"},"operations":["read","append"]}]),
    );
    let pid = k.instances[&id].pid;
    let resource = k.pool.grants_for(pid).unwrap()[0].resource_id.clone();
    let block = storage.join(&resource).join("rows.jsonl.tmp");
    fs::create_dir_all(&block).unwrap();
    let child = send(&mut k, &id, "root");
    let reply = FileMessage::success(Some(json!(child)), json!("answer"));
    k.finish_inflight(&child, &reply).unwrap();
    k.finish_inflight(&child, &reply).unwrap();
    assert_eq!(k.pool.store.memory.latest_seq(&resource).unwrap(), 0);
    assert_eq!(
        k.broker.results[&("kernel".into(), "root".into())]["completed"],
        false
    );
    assert_eq!(
        k.sessions
            .events
            .iter()
            .filter(|e| e.request_id == "root" && e.kind == "command.failed")
            .count(),
        1
    );
    assert!(
        !k.sessions
            .events
            .iter()
            .any(|e| e.kind == "command.completed")
    );
    fs::remove_dir(&block).unwrap();
    let child = send(&mut k, &id, "retry");
    k.finish_inflight(
        &child,
        &FileMessage::success(Some(json!(child)), json!("answer")),
    )
    .unwrap();
    assert_eq!(k.pool.store.memory.latest_seq(&resource).unwrap(), 2);
    assert!(k.commands.is_empty() && k.snapshots.is_empty() && k.roots.is_empty());
}

#[test]
fn queued_exclusive_tool_rechecks_authorization_and_never_forks() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let caller = process(
        &mut k,
        "caller",
        json!([{"kind":"tool","alias":"tools","identity":{"id":"workspace"},"operations":["call"]}]),
    );
    let tool = process(
        &mut k,
        "reader",
        json!([{"kind":"file","alias":"workspace","identity":{"root":temp.0},"operations":["read"],"share":false}]),
    );
    k.tool_instances.insert("reader".into(), tool.clone());
    k.config.get_mut(&tool).unwrap().scheduling.replicable = true;
    let scope = k.tool_scope(&k.instances[&tool]).unwrap();
    k.config.get_mut(&caller).unwrap().tools.insert(
        "read".into(),
        ToolBinding {
            capability: "reader".into(),
            scope,
            schema: Value::Null,
        },
    );
    let request = send(&mut k, &caller, "root");
    let p = &k.instances[&caller];
    let who = crate::communication::identity::Identity {
        connection_id: p.connection_id.clone(),
        instance_id: caller.clone(),
        pid: p.pid,
        generation: p.generation,
        role: "capability".into(),
        epoch: k.epoch.clone(),
    };
    let handle = k.pool.grants_for(p.pid).unwrap()[0].handle.clone();
    k.broker.begin(&tool).unwrap();
    k.operate(
        &who,
        &json!({"request_id":request,"handle":handle,"operation":"call",
        "arguments":{"name":"read","body":{"file_path":"log.txt"}}}),
        Some(json!(5)),
    )
    .unwrap();
    assert_eq!(k.pending.len(), 1);
    assert_eq!(k.instances.len(), 2);
    k.pool.revoke(&handle).unwrap();
    k.broker.end(&tool);
    k.advance_pending().unwrap();
    assert!(k.pending.is_empty());
    assert_eq!(k.broker.inflight.len(), 1);
    assert!(!k.broker.busy.contains(&tool));
}

#[test]
fn timed_out_start_releases_unshared_dependency_and_unrelated_waiters_do_not_pin_peers() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let caller = process(&mut k, "caller", json!([]));
    let tool = process(&mut k, "tool", json!([]));
    let other = process(&mut k, "other", json!([]));
    let peer = process(&mut k, "peer", json!([]));
    let since = Instant::now() - Duration::from_secs(90);
    k.managed.insert(tool.clone(), since);
    k.instances.get_mut(&tool).unwrap().ready = false;
    k.tool_instances.insert("tool".into(), tool.clone());
    assert_eq!(k.ensure_tool("tool").unwrap(), tool);
    k.managed.insert(peer.clone(), since);
    let reply = Reply {
        caller: k.administrator(),
        rpc: None,
        id: "start".into(),
    };
    k.startups.push(Startup {
        reply: reply.clone(),
        ids: vec![caller.clone()],
        dependencies: vec![tool.clone()],
        model: false,
        since,
    });
    k.broker.begin(&other).unwrap();
    k.pending.push_back(Pending::Pinned {
        reply: Reply {
            id: "queued".into(),
            ..reply
        },
        target: k.instances[&other].clone(),
        kind: "tool".into(),
        body: Value::Null,
        selector: String::new(),
        sender: None,
    });
    k.advance_jobs().unwrap();
    assert_eq!(k.instances.len(), 1);
    assert!(k.instances.contains_key(&other));
    assert!(k.managed.is_empty() && k.tool_instances.is_empty());
    assert_eq!(k.pending.len(), 1);
}

#[test]
fn cancelled_model_waiter_and_exited_provider_are_never_dispatched() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let provider = process(&mut k, "provider", json!([]));
    k.provider = provider.clone();
    let admin = k.administrator();
    for id in ["cancel", "exit", "expired"] {
        k.model_request(
            &admin,
            Some(json!(id)),
            &json!("same"),
            Some(id.into()),
            None,
        )
        .unwrap();
    }
    k.cancel_tree(&admin, "cancel").unwrap();
    k.cancel_tree(&admin, "cancel").unwrap();
    k.deadlines.insert("expired".into(), Instant::now());
    k.stop(&admin, &json!({"instance_id":provider})).unwrap();
    k.provider = process(&mut k, "replacement", json!([]));
    k.advance_jobs().unwrap();
    assert!(k.models.is_empty() && !k.drive.busy() && k.roots.is_empty());
    assert!(k.broker.inflight.is_empty());
    for id in ["cancel", "exit", "expired"] {
        assert_eq!(
            k.sessions
                .events
                .iter()
                .filter(|e| e.request_id == id && e.kind == "command.failed")
                .count(),
            1
        );
    }
}

#[test]
fn cancelled_request_drains_before_capacity_reuse_and_keeps_its_sibling() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let id = process(&mut k, "scheduler", json!([]));
    k.config.get_mut(&id).unwrap().scheduling =
        serde_json::from_value(json!({"thread_safe":true,"capacity":2})).unwrap();
    let first = send(&mut k, &id, "A");
    let second = send(&mut k, &id, "B");
    let pid = k.instances[&id].pid;
    let running = k.running();
    assert_ne!(running[0]["task_id"], running[1]["task_id"]);
    let who = k
        .sessions
        .identity_of(&k.epoch, &k.instances[&id].connection_id)
        .unwrap();
    assert_eq!(k.snapshot(&who).unwrap()["running"], json!([]));
    assert_eq!(k.tasks[&pid].threads().len(), 2);
    k.cancel_tree(&k.administrator(), "A").unwrap();
    assert!(!k.has_room(&id, &json!("same")).unwrap());
    assert_eq!(k.running()[0]["request_id"], "B");
    for child in [&second, &first] {
        let reply = FileMessage::success(Some(json!(child)), json!("answer"));
        k.finish_inflight(child, &reply).unwrap();
        k.finish_inflight(child, &reply).unwrap();
    }
    assert_eq!(k.tasks[&pid].threads().len(), 1);
    assert_eq!(k.tasks[&pid].first().state, "idle");
    assert_eq!(k.running(), json!([]));
    assert!(k.roots.is_empty() && k.broker.inflight.is_empty());
    assert_eq!(
        k.broker.results[&("kernel".into(), "A".into())]["cancelled"],
        true
    );
    assert_eq!(
        k.broker.results[&("kernel".into(), "B".into())]["completed"],
        true
    );
    assert_eq!(
        k.sessions
            .events
            .iter()
            .filter(|e| e.kind.starts_with("command."))
            .count(),
        2
    );
}

#[test]
fn failed_replica_is_replaced_by_a_matching_ready_peer() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let caller = process(
        &mut k,
        "caller",
        json!([{
            "kind":"tool","alias":"tools","identity":{"id":"workspace"},"operations":["call"]
        }]),
    );
    let grant = json!([{"kind":"file","alias":"workspace","identity":{"root":temp.0},
        "operations":["read"],"share":true}]);
    let primary = process(&mut k, "reader", grant.clone());
    let replica = process(&mut k, "reader", grant.clone());
    for id in [&primary, &replica] {
        k.config.get_mut(id).unwrap().scheduling.replicable = true;
    }
    let scope = k.tool_scope(&k.instances[&primary]).unwrap();
    assert_eq!(scope, k.tool_scope(&k.instances[&replica]).unwrap());
    assert_ne!(
        k.pool.grants_for(k.instances[&primary].pid).unwrap()[0].handle,
        k.pool.grants_for(k.instances[&replica].pid).unwrap()[0].handle
    );
    k.tool_instances.insert("reader".into(), primary.clone());
    k.config.get_mut(&caller).unwrap().tools.insert(
        "read".into(),
        ToolBinding {
            capability: "reader".into(),
            scope,
            schema: Value::Null,
        },
    );
    k.broker.begin(&primary).unwrap();
    k.managed.insert(replica.clone(), Instant::now());
    k.instances.get_mut(&replica).unwrap().ready = false;
    let request = send(&mut k, &caller, "root");
    let who = k
        .sessions
        .identity_of(&k.epoch, &k.instances[&caller].connection_id)
        .unwrap();
    let handle = k.pool.grants_for(who.pid).unwrap()[0].handle.clone();
    k.operate(
        &who,
        &json!({"request_id":request,"handle":handle,"operation":"call",
        "arguments":{"name":"read","body":{"file_path":"a.txt"}}}),
        Some(json!(7)),
    )
    .unwrap();
    k.advance_pending().unwrap();
    assert_eq!(k.pending.len(), 1);
    assert_eq!(k.instances.len(), 3);
    k.stop(&k.administrator(), &json!({"instance_id":replica}))
        .unwrap();
    k.broker.end(&primary);
    k.advance_pending().unwrap();
    assert!(k.pending.is_empty() && k.broker.busy.contains(&primary));
    assert_eq!(k.broker.inflight.len(), 2);
    let replacement = process(&mut k, "reader", grant);
    k.managed.insert(replacement.clone(), Instant::now());
    k.stop(&k.administrator(), &json!({"instance_id":primary}))
        .unwrap();
    assert_eq!(k.ensure_tool("reader").unwrap(), replacement);
}

#[test]
fn duplicate_model_mail_cannot_end_a_live_provider_call() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    k.provider = process(&mut k, "provider", json!([]));
    let admin = k.administrator();
    k.model_request(
        &admin,
        Some(json!(1)),
        &json!("Q"),
        Some("turn".into()),
        None,
    )
    .unwrap();
    let id = k.drive.book.grant(0, None).unwrap();
    let dir = mailbox::model_results_dir(&k.fs_root, &k.epoch);
    for _ in 0..2 {
        mailbox::post_model_call(&k.fs_root, &k.epoch, &id, &json!({"body":"Q"})).unwrap();
        k.drain_model_calls().unwrap();
        assert_eq!(k.broker.inflight.len(), 1);
        assert!(mailbox::poll(&dir).unwrap().is_empty());
    }
    k.cancel_tree(&admin, "turn").unwrap();
    assert_eq!(k.drive.book.core_for(&id), Some(0));
    k.stop(&admin, &json!({"instance_id":k.provider})).unwrap();
    assert_eq!(mailbox::poll(&dir).unwrap().len(), 1);
    assert!(k.broker.inflight.is_empty());
}

#[test]
fn concurrent_requests_keep_separate_clocks_and_cache_hits_are_reused() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let id = process(&mut k, "scheduler", json!([]));
    k.config.get_mut(&id).unwrap().scheduling =
        serde_json::from_value(json!({"thread_safe":true,"capacity":2})).unwrap();
    let first = send(&mut k, &id, "A");
    let second = send(&mut k, &id, "B");
    k.finish_inflight(
        &second,
        &FileMessage::success(Some(json!(&second)), json!({"ok": true})),
    )
    .unwrap();
    k.finish_inflight(
        &first,
        &FileMessage::success(Some(json!(&first)), json!({"ok": false, "error": "denied"})),
    )
    .unwrap();
    let a = k
        .index
        .requests
        .iter()
        .find(|row| row.request_id == "A")
        .cloned()
        .expect("A");
    let b = k
        .index
        .requests
        .iter()
        .find(|row| row.request_id == "B")
        .cloned()
        .expect("B");
    assert!(a.duration_ms.is_some() && b.duration_ms.is_some());
    assert_eq!(a.business_status, "failed");
    assert_eq!(b.business_status, "ok");
    assert_ne!(a.request_id, b.request_id);
    let cached = k
        .begin_broker(
            &k.administrator(),
            &json!({"target": id, "method": "tool", "request_id": "B", "params": "same"}),
            Some(json!("B2")),
        )
        .unwrap();
    assert_eq!(cached["completed"], true);
    assert!(k.clocks.get("B").is_some_and(|clock| clock.reused));
}

#[test]
fn queued_cancel_records_wait_without_dispatch_time() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let id = process(&mut k, "serial", json!([]));
    let first = send(&mut k, &id, "hold");
    let reply = Reply {
        caller: k.administrator(),
        rpc: Some(json!("wait")),
        id: "wait".into(),
    };
    k.deliver(
        &reply,
        k.instances[&id].clone(),
        "tool",
        json!("later"),
        "",
        None,
    )
    .unwrap();
    assert_eq!(k.pending.len(), 1);
    k.cancel_tree(&k.administrator(), "wait").unwrap();
    k.advance_pending().unwrap();
    k.finish_inflight(
        &first,
        &FileMessage::success(Some(json!(first)), json!({"ok": true})),
    )
    .unwrap();
    let clock = k.clocks.get("wait").expect("queued clock");
    assert!(clock.queued.is_some());
    assert!(clock.dispatched.is_none());
    assert!(clock.user_wait_ended);
}

#[test]
fn queued_tool_calls_are_not_replayed_after_authorization_changes() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let writer = process(
        &mut k,
        "writer",
        json!([{"kind":"file","identity":{"root":temp.0},"alias":"workspace","operations":["write"]}]),
    );
    let a = process(
        &mut k,
        "caller",
        json!([{"kind":"tool","alias":"tools","identity":{"id":"writer"},"operations":["call"],"constraints":{"paths":["report.md"]}}]),
    );
    let caller = k
        .sessions
        .identity_of(&k.epoch, &k.instances[&a].connection_id)
        .unwrap();
    let target = k.instances[&writer].clone();
    let params = json!({"request_id":"writer_1","expected_epoch":k.epoch,"expected_instance_id":writer,"argv":["load","tool",target.pid.to_string(),"--",r#"{"file_path":"report.md","content":"hello"}"#]});
    let dispatch = |k: &mut KernelRuntime, params: Value| {
        k.defer_reply = false;
        k.dispatch(
            &caller,
            &FileMessage::request(json!(1), "command.execute", params),
        )
    };
    let mut stale = params.clone();
    stale["expected_instance_id"] = json!("other");
    stale["request_id"] = json!("stale");
    assert!(dispatch(&mut k, stale).is_err());
    assert!(dispatch(&mut k,json!({"request_id":"start","expected_epoch":caller.epoch,"text":"process start writer"})).is_err());
    k.broker.begin(&writer).unwrap();
    dispatch(&mut k, params.clone()).unwrap();
    assert_eq!(
        dispatch(&mut k, params.clone()).unwrap()["status"],
        "pending"
    );
    assert_eq!(k.pending.len(), 1);
    k.suspend_provider().unwrap();
    k.broker.end(&writer);
    k.advance_pending().unwrap();
    assert!(k.pending.is_empty() && k.broker.inflight.is_empty());
    assert!(dispatch(&mut k, params).is_err());
    assert!(!temp.0.join("report.md").exists());
}

#[test]
fn native_tool_calls_use_selected_pid_and_recheck_its_schema() {
    use crate::{
        command::grammar::dispatch,
        runtime::lp::tests::{pack, sample_descriptor},
    };
    let temp = Temp::new();
    let plugins = temp.0.join("plugins");
    fs::create_dir_all(&plugins).unwrap();
    let mut schema = json!({"name":"bash","parameters":{"type":"object","properties":{"command":{"type":"string"},"description":{"type":"string"}},"required":["command"]}});
    for cap in ["tools.bash", "tools.bash_persistent", "assembler"] {
        let mut d = sample_descriptor(cap);
        d["model_input"] = json!(cap == "assembler");
        d["schemas"] = json!([schema]);
        if cap == "tools.bash" {
            d["schemas"][0]["parameters"]["required"] = json!(["command", "description"]);
        }
        fs::write(plugins.join(format!("{cap}.lp")), pack(&d, None)).unwrap();
    }
    let mut k = runtime(&temp);
    let ctx = process(&mut k, "assembler", json!([]));
    let a = process(&mut k, "tools.bash", json!([]));
    let b = process(&mut k, "tools.bash_persistent", json!([]));
    let c = process(&mut k, "tools.bash_persistent", json!([]));
    k.provider = process(&mut k, "provider", json!([]));
    let pid = k.instances[&c].pid;
    let peer = k.instances[&b].pid;
    let first = k.instances[&a].pid;
    schema["parameters"]["properties"]["pid"] = json!({"type":"integer"});
    schema["parameters"]["properties"]["with_model"] = json!({"type":"boolean"});
    schema["parameters"]["required"] = json!(["pid", "with_model", "command"]);
    k.continuations.insert("auto".into(), Default::default());
    let child = send(&mut k, &ctx, "auto");
    let start = json!({"name":"process_start","parameters":{"properties":{"capability":{"enum":["tools.bash","tools.bash_persistent"]}}}});
    k.finish_inflight(
        &child,
        &FileMessage::success(
            Some(json!(child)),
            json!({"messages":[{"role":"user","content":"test"}],"tools":[schema,start]}),
        ),
    )
    .unwrap();
    assert_eq!(k.running().as_array().unwrap().len(), 1);
    let cmd = r#"echo "a b" -- ok"#;
    let call = |k: &KernelRuntime, p: i64| {
        k.tool_command(
            "auto",
            "bash",
            json!({"pid":p,"with_model":true,"command":cmd}),
        )
    };
    assert!(call(&k, first).is_err());
    assert!(call(&k, -1).is_err());
    assert!(
        k.tool_command("auto", "bash", json!({"with_model":true,"command":cmd}))
            .is_err()
    );
    assert_eq!(call(&k,pid).unwrap(),dispatch::parse(&json!({"argv":["load","tool",pid.to_string(),"with","model","--",json!({"command":cmd}).to_string()]})).unwrap());
    k.policies
        .disabled
        .insert("tools.bash".into(), "disabled".into());
    assert!(call(&k, peer).is_ok());
    assert!(
        k.tool_command(
            "auto",
            "bash",
            json!({"pid":first,"with_model":true,"command":cmd,"description":"test"})
        )
        .is_err()
    );
    let admin = k.administrator();
    k.stop(&admin, &json!({"instance_id":c})).unwrap();
    assert!(call(&k, pid).is_err());
    assert!(call(&k, peer).is_ok());
    k.cancel_tree(&admin, "auto").unwrap();
    k.advance_jobs().unwrap();
    assert!(k.commands.is_empty() && k.continuations.is_empty() && k.models.is_empty());
    assert_eq!(
        k.sessions
            .events
            .iter()
            .filter(|e| e.request_id == "auto" && e.kind == "command.failed")
            .count(),
        1
    );
}
