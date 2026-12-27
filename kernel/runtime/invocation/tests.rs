use crate::{
    file_system::{message::FileMessage, paths},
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
fn explicit_target_is_private_and_waiters_never_move_to_an_idle_peer() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let claims = json!([
        {"kind":"process","alias":"start","identity":{"id":"tools.read"},"operations":["start"]},
        {"kind":"tool","alias":"tools","identity":{"id":"tools.read"},"operations":["call"]}
    ]);
    let a = process(&mut k, "ctx", claims.clone());
    let b = process(&mut k, "ctx", claims);
    let owner = k
        .sessions
        .identity_of(&k.epoch, &k.instances[&a].connection_id)
        .unwrap();
    let other = k
        .sessions
        .identity_of(&k.epoch, &k.instances[&b].connection_id)
        .unwrap();
    let x = process(&mut k, "tools.read", json!([]));
    let y = process(&mut k, "tools.read", json!([]));
    let target = k.instances[&x].clone();
    k.bind_started_tool(&owner, &x).unwrap();
    k.bind_started_tool(&other, &y).unwrap();
    assert!(
        k.list(&owner)
            .unwrap()
            .as_array()
            .unwrap()
            .iter()
            .any(|p| p["pid"] == target.pid)
    );
    assert!(
        !k.list(&other)
            .unwrap()
            .as_array()
            .unwrap()
            .iter()
            .any(|p| p["pid"] == target.pid)
    );
    assert!(k.authorize_tool(&other, &target, &json!({})).is_err());
    assert!(
        k.invoke(
            &Reply {
                caller: other.clone(),
                rpc: None,
                id: "probe".into()
            },
            &crate::command::grammar::dispatch::Command::Ping(target.pid.to_string())
        )
        .is_err()
    );
    k.bind_started_tool(&owner, &y).unwrap();
    let reply = Reply {
        caller: owner.clone(),
        rpc: None,
        id: "waiting".into(),
    };
    k.broker.begin(&x).unwrap();
    k.deliver(&reply, target.clone(), "tool", json!({}), "", None)
        .unwrap();
    k.advance_pending().unwrap();
    assert_eq!(k.pending.len(), 1);
    assert_eq!(k.instances.len(), 4);
    assert!(k.broker.inflight.is_empty());
    let handle = k
        .pool
        .grants_for(owner.pid)
        .unwrap()
        .iter()
        .find(|g| g.kind == "tool")
        .unwrap()
        .handle
        .clone();
    k.pool.revoke(&handle).unwrap();
    k.broker.end(&x);
    k.advance_pending().unwrap();
    assert!(k.pending.is_empty() && k.broker.inflight.is_empty());
    assert!(
        k.authorize_tool(&other, &k.instances[&y], &json!({}))
            .is_ok()
    );
}

#[test]
fn cancelled_model_waiter_and_exited_provider_are_never_dispatched() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let provider = process(&mut k, "provider", json!([]));
    k.provider = provider.clone();
    let admin = k.administrator();
    for id in ["cancel", "exit"] {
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
    k.stop(&admin, &json!({"instance_id":provider})).unwrap();
    k.provider = process(&mut k, "replacement", json!([]));
    k.advance_jobs().unwrap();
    assert!(k.models.is_empty() && !k.drive.busy() && k.roots.is_empty());
    assert!(k.broker.inflight.is_empty());
    for id in ["cancel", "exit"] {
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
fn timed_out_start_releases_only_the_explicit_process() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let p = process(&mut k, "reader", json!([]));
    k.instances.get_mut(&p).unwrap().ready = false;
    k.startups.push(Startup {
        reply: Reply {
            caller: k.administrator(),
            id: "late".into(),
            rpc: None,
        },
        ids: vec![p.clone()],
        model: false,
        since: Instant::now() - Duration::from_secs(30),
    });
    k.advance_jobs().unwrap();
    assert!(!k.instances.contains_key(&p));
}

#[test]
fn duplicate_model_request_cannot_end_a_live_provider_call() {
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
    let (reply, rx) = std::sync::mpsc::channel();
    k.submit_model_call(crate::scheduler::model_core::provider::Request {
        id: id.clone(),
        params: json!({"body":"Q"}),
        reply,
    });
    let (reply, duplicate) = std::sync::mpsc::channel();
    k.submit_model_call(crate::scheduler::model_core::provider::Request {
        id: id.clone(),
        params: json!({"body":"Q"}),
        reply,
    });
    assert!(duplicate.try_recv().unwrap().is_err());
    assert_eq!(k.broker.inflight.len(), 1);
    assert!(rx.try_recv().is_err());
    k.cancel_tree(&admin, "turn").unwrap();
    assert_eq!(k.drive.book.core_for(&id), Some(0));
    k.stop(&admin, &json!({"instance_id":k.provider})).unwrap();
    assert!(rx.try_recv().unwrap().is_err());
    assert!(rx.try_recv().is_err());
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
    drain(&mut k);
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
        json!([{"kind":"tool","alias":"tools","identity":{"id":"writer"},"operations":["call"],"constraints":{"paths":["report.md"],"targets":[writer]}}]),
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

fn model_tools(temp: &Temp) -> (KernelRuntime, String, String, String, String) {
    use crate::runtime::lp::tests::{pack, sample_descriptor};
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
    let mut k = runtime(temp);
    let caps = json!(["tools.bash", "tools.bash_persistent"]);
    let ctx = process(
        &mut k,
        "assembler",
        json!([
    {"kind":"memory","alias":"memory","identity":{"scope":"chat"},"operations":["read","append"]},
    {"kind":"process","alias":"start","identity":{"id":"*"},"operations":["start"],"constraints":{"targets":caps}},
    {"kind":"tool","alias":"tools","identity":{"id":"*"},"operations":["call"],"constraints":{"tools":caps}}]),
    );
    let a = process(&mut k, "tools.bash", json!([]));
    let b = process(&mut k, "tools.bash_persistent", json!([]));
    let c = process(&mut k, "tools.bash_persistent", json!([]));
    k.provider = process(&mut k, "provider", json!([]));
    let who = k
        .sessions
        .identity_of(&k.epoch, &k.instances[&ctx].connection_id)
        .unwrap();
    for id in [&a, &b, &c] {
        k.bind_started_tool(&who, id).unwrap();
    }
    schema["parameters"]["properties"]["pid"] = json!({"type":"integer"});
    schema["parameters"]["properties"]["with_model"] = json!({"type":"boolean"});
    schema["parameters"]["required"] = json!(["pid", "with_model", "command"]);
    let grants = k.pool.grants_for(who.pid).unwrap().to_vec();
    crate::scheduler::access::remember_turn_pair(
        &mut k.pool,
        &grants,
        "question",
        "answer",
        Default::default(),
    )
    .unwrap();
    let params = json!({"request_id":"auto","argv":[
        "load","tool",who.pid.to_string(),"with","model","--","same"
    ]});
    k.execute_command(
        &k.administrator(),
        &FileMessage::request(json!("auto"), "command.execute", params),
    )
    .unwrap();
    let child = k.broker.inflight.keys().next().unwrap().clone();
    let start = json!({"name":"process_start","parameters":{"properties":{"capability":{"enum":["tools.bash","tools.bash_persistent"]}}}});
    let show = json!({"name":"process_show","parameters":{"required":["pid","selector"],"properties":{
        "pid":{"type":"integer"},"selector":{"type":"string"},"version":{"type":"integer"},
        "start":{"type":"integer"},"end":{"type":"integer"},"offset":{"type":"integer"}
    }}});
    k.finish_inflight(
        &child,
        &FileMessage::success(
            Some(json!(child)),
            json!({"messages":[{"role":"user","content":"test"}],"tools":[schema,start,show]}),
        ),
    )
    .unwrap();
    (k, ctx, a, b, c)
}

#[test]
fn native_tool_calls_use_selected_pid_and_recheck_its_schema() {
    use crate::command::grammar::dispatch;
    let temp = Temp::new();
    let (mut k, ctx, a, b, c) = model_tools(&temp);
    let who = k
        .sessions
        .identity_of(&k.epoch, &k.instances[&ctx].connection_id)
        .unwrap();
    let pid = k.instances[&c].pid;
    let peer = k.instances[&b].pid;
    let first = k.instances[&a].pid;
    assert_eq!(k.running().as_array().unwrap().len(), 1);
    let model = k.models.values().next().unwrap();
    let exec = model.owner.as_ref().unwrap();
    assert_eq!(exec.pid, who.pid);
    assert!(k.tasks[&who.pid].get(&exec.task_id).is_some());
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
    k.stop(&admin, &json!({"instance_id":ctx})).unwrap();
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

fn finish_model(k: &mut KernelRuntime, blocks: Value) {
    // Simulate completion of the model already queued by begin_continuation.
    let model = k.models.keys().next().unwrap().clone();
    assert!(k.drive.withdraw(&model));
    k.models.remove(&model);
    k.roots.remove(&model);
    k.accept_model_turn("auto", Ok(json!({"type":"model_turn","blocks":blocks})))
        .unwrap();
}

fn show_call(k: &mut KernelRuntime, args: Value) -> String {
    finish_model(
        k,
        json!([{"type":"tool-call","id":"show","name":"process_show","arguments":args}]),
    );
    k.resume_ready_turns().unwrap();
    let body = &k.drive.turns.values().next().unwrap().body;
    let reply = body["messages"].as_array().unwrap().last().unwrap();
    assert_eq!(reply["tool_call_id"], "show");
    reply["content"].as_str().unwrap().into()
}

#[test]
fn process_show_uses_command_grammar_and_only_the_turns_history() {
    use crate::command::grammar::dispatch;
    let temp = Temp::new();
    let (mut k, ctx, a, _, _) = model_tools(&temp);
    let pid = k.instances[&ctx].pid;
    let page = k.snapshots["auto"]
        .read(&mut k.pool.store.memory, Some(pid))
        .unwrap();
    let link = &page["items"][0]["_links"]["read"];
    assert_eq!(link["selector"], "message/0");
    assert_eq!(link["pid"], pid);
    let args = json!({"pid":pid,"selector":"message/0-1"});
    assert_eq!(
        k.tool_command("auto", "process_show", args.clone())
            .unwrap(),
        dispatch::parse(&json!({"text":format!("process show {pid} message/0-1")})).unwrap()
    );
    assert_eq!(show_call(&mut k, args), "question\nanswer");
    let grants = k.pool.grants_for(pid).unwrap().to_vec();
    crate::scheduler::access::remember(&mut k.pool, &grants, "user", "later", "asked").unwrap();
    let other = k.instances[&a].pid;
    for args in [
        json!({"pid":pid,"selector":"message/0","version":99}),
        json!({"pid":pid,"selector":"message/1-2"}),
        json!({"pid":pid,"selector":"system/0"}),
        json!({"pid":pid,"selector":""}),
        json!({"pid":other,"selector":"message/0"}),
    ] {
        let error: Value = serde_json::from_str(&show_call(&mut k, args)).unwrap();
        assert!(error["error"].is_string());
    }
    k.cancel_tree(&k.administrator(), "auto").unwrap();
}

fn tool_pair(k: &mut KernelRuntime, b: &str, c: &str, send: bool) -> (String, String) {
    let call = |target: &str| {
        json!({"type":"tool-call","name":"bash","id":target,
        "arguments":{"pid":k.instances[target].pid,"command":"echo ok","with_model":send}})
    };
    let blocks = json!([call(b), call(c)]);
    finish_model(k, blocks);
    let child = |target: &str| {
        k.broker
            .inflight
            .values()
            .find(|j| j.target_instance == target)
            .unwrap()
            .child_request_id
            .clone()
    };
    (child(b), child(c))
}

fn tool_reply(k: &mut KernelRuntime, instance: &str, message: FileMessage) {
    let session = k.instances[instance].connection_id.clone();
    k.handle_session(&session, &message).unwrap();
    k.resume_ready_turns().unwrap();
}
fn drain(k: &mut KernelRuntime) {
    let until = Instant::now() + Duration::from_secs(15);
    while k.archive_jobs.active() {
        k.drain_archives().unwrap();
        assert!(Instant::now() < until);
        std::thread::sleep(Duration::from_millis(5));
    }
}
#[test]
fn six_minute_mock_tool_resumes_the_model_and_returns_one_answer() {
    let temp = Temp::new();
    let (mut k, _, _, b, c) = model_tools(&temp);
    let admin = k.administrator();
    k.sessions.open_session(&admin);
    k.transport.attach_test(&admin.connection_id);
    let (fast, slow) = tool_pair(&mut k, &b, &c, true);
    let delivery = k.transport.test_replies[&k.instances[&c].connection_id]
        .try_iter()
        .find(|m| m.request_id == slow)
        .unwrap();
    assert!(delivery.params.get("deadline_ms").is_none());
    tool_reply(
        &mut k,
        &b,
        FileMessage::success(Some(json!(fast)), json!("ok")),
    );
    // Simulate six minutes of elapsed time for the request and its slow tool.
    let elapsed = Duration::from_secs(360);
    k.clocks.get_mut("auto").unwrap().accepted -= elapsed;
    k.broker.inflight.get_mut(&slow).unwrap().started -= elapsed;
    k.advance_jobs().unwrap();
    assert!(k.continuations.contains_key("auto"));
    assert!(!k.broker.is_cancelled(&slow));
    tool_reply(
        &mut k,
        &c,
        FileMessage::success(Some(json!(slow)), json!("done")),
    );
    assert_eq!(k.models.len(), 1);
    finish_model(&mut k, json!([{"type":"text","text":"six-minute answer"}]));
    let replies = &k.transport.test_replies[&admin.connection_id];
    let reply = replies.try_recv().unwrap();
    assert!(
        reply
            .result
            .unwrap()
            .to_string()
            .contains("six-minute answer")
    );
    assert!(replies.try_recv().is_err());
    assert!(k.models.is_empty() && k.continuations.is_empty());
}

#[test]
fn slow_last_tool_resumes_once_even_with_locked_git() {
    use crate::file_system::context;
    let temp = Temp::new();
    let (mut k, _, _, b, c) = model_tools(&temp);
    k.git.initialize().unwrap();
    let lock = k.git.root.join(".git/index.lock");
    fs::write(&lock, b"external").unwrap();
    let (first, last) = tool_pair(&mut k, &b, &c, true);
    let payload = "large".repeat(40001);
    let count = k.index.messages.len();
    let manifests = k.index.requests.len();
    tool_reply(
        &mut k,
        &c,
        FileMessage::success(Some(json!(last)), json!(payload)),
    );
    assert!(k.models.is_empty());
    assert_eq!(k.index.messages.len(), count);
    assert_eq!(k.index.requests.len(), manifests);
    assert!(
        !paths::live_dir(&k.fs_root, &c, &last)
            .join("manifest.json")
            .exists()
    );
    assert!(!paths::records_dir(&k.fs_root).join("bodies").exists());
    tool_reply(
        &mut k,
        &b,
        FileMessage::failure(Some(json!(first)), -32000, "request failed"),
    );
    assert_eq!(k.models.len(), 1);
    assert_eq!(k.index.requests.len(), manifests);
    drain(&mut k);
    assert_eq!(k.index.requests.len(), manifests + 4);
    let request = k
        .index
        .messages
        .iter()
        .rev()
        .find(|m| m.method == "model.run")
        .unwrap();
    let record =
        context::read_stored(&paths::records_dir(&k.fs_root).join(&request.relative)).unwrap();
    let input = context::materialize(&k.fs_root, &record.message).unwrap();
    let messages = &input.params["messages"];
    assert_eq!(messages[2]["tool_call_id"], b);
    assert!(
        messages[2]["content"]
            .as_str()
            .unwrap()
            .contains("request failed")
    );
    assert_eq!(messages[3]["tool_call_id"], c);
    assert_eq!(messages[3]["content"], payload);
    let owner = k.turn_identity("auto").unwrap();
    let entry = &k.pool.store.memory.results[&owner.instance_id].entries[0];
    let selector = format!("result/{}", entry.reference);
    let mut args = json!({"pid":owner.pid,"selector":selector,"version":2,"start":1,"end":1});
    assert!(show_call(&mut k, args.clone()).contains("version mismatch"));
    args["version"] = json!(1);
    let command = format!(
        "process show {} {} --version 1 --start 1 --end 1",
        owner.pid, selector
    );
    assert_eq!(
        k.tool_command("auto", "process_show", args.clone())
            .unwrap(),
        crate::command::grammar::dispatch::parse(&json!({"text":command})).unwrap()
    );
    let segment: Value = serde_json::from_str(&show_call(&mut k, args.clone())).unwrap();
    assert_eq!(segment["content"], &payload[..200000]);
    assert_eq!(segment["next_offset"], 200000);
    args["offset"] = segment["next_offset"].clone();
    assert_eq!(show_call(&mut k, args.clone()), &payload[200000..]);
    let grant = k.pool.store.memory.results[&owner.instance_id].entries[0]
        .grant
        .clone();
    k.pool.revoke(&grant).unwrap();
    assert!(k.tool_command("auto", "process_show", args).is_err());
    k.cancel_tree(&k.administrator(), "auto").unwrap();
    assert!(
        k.pool
            .store
            .memory
            .results
            .get(&owner.instance_id)
            .is_none_or(|store| store.entries.is_empty())
    );
    assert_eq!(fs::read(&lock).unwrap(), b"external");
    fs::remove_file(lock).unwrap();
}

#[test]
fn history_keeps_newest_preview_and_stops_at_first_over_budget_link() {
    let temp = Temp::new();
    let (mut k, _, _, b, c) = model_tools(&temp);
    let (first, second) = tool_pair(&mut k, &b, &c, true);
    let medium = "A".repeat(4097);
    tool_reply(
        &mut k,
        &b,
        FileMessage::success(Some(json!(first)), json!(medium)),
    );
    tool_reply(
        &mut k,
        &c,
        FileMessage::success(Some(json!(second)), json!("🚀".repeat(40000))),
    );
    let input = &k.drive.turns.values().next().unwrap().body["messages"];
    assert!(
        input
            .as_array()
            .unwrap()
            .iter()
            .any(|m| m["content"] == medium)
    );

    // A small older link would fit after the newest link, but the middle one cannot.
    tool_pair(&mut k, &b, &c, true);
    let ids: Vec<_> = k
        .broker
        .inflight
        .values()
        .map(|j| j.parent_request_id.clone())
        .collect();
    k.record_tool_result("auto", &ids[0], Ok(json!("🌍".repeat(40001))));
    k.record_tool_result("auto", &ids[1], Err(crate::KernelError::value("no result")));
    let owner = k.turn_identity("auto").unwrap();
    k.pool
        .store
        .memory
        .results
        .get_mut(&owner.instance_id)
        .unwrap()
        .finish("auto", true);
    k.resume_ready_turns().unwrap();
    let input = &k.drive.turns.values().next().unwrap().body["messages"];
    let links = input
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|m| serde_json::from_str::<Value>(m["content"].as_str()?).ok())
        .find_map(|m| m.get("previous_tool_results").cloned())
        .unwrap();
    assert_eq!(links.as_array().unwrap().len(), 1);
    assert_eq!(links[0]["preview"], "🌍".repeat(40000));
    k.cancel_tree(&k.administrator(), "auto").unwrap();
}

#[test]
fn oversized_result_is_delivered_without_a_dangling_reference() {
    let temp = Temp::new();
    let (mut k, _, _, b, c) = model_tools(&temp);
    tool_pair(&mut k, &b, &c, true);
    let payload = "z".repeat(16 * 1024 * 1024);
    let ids: Vec<_> = k
        .broker
        .inflight
        .values()
        .map(|j| j.parent_request_id.clone())
        .collect();
    k.record_tool_result("auto", &ids[0], Ok(json!(payload)));
    k.record_tool_result("auto", &ids[1], Err(crate::KernelError::value("no result")));
    k.resume_ready_turns().unwrap();
    let messages = k.drive.turns.values().next().unwrap().body["messages"]
        .as_array()
        .unwrap();
    assert!(messages.iter().any(|m| m["content"] == payload));
    assert!(k.continuations["auto"].visible.is_empty());
    k.cancel_tree(&k.administrator(), "auto").unwrap();
}

#[test]
fn private_results_and_partial_cancellation_flush_only_completed_calls() {
    for cancel in [true, false] {
        let temp = Temp::new();
        let (mut k, _, _, b, c) = model_tools(&temp);
        let admin = k.administrator();
        k.sessions.open_session(&admin);
        k.transport.attach_test(&admin.connection_id);
        let (first, last) = tool_pair(&mut k, &b, &c, false);
        tool_reply(
            &mut k,
            &b,
            FileMessage::success(Some(json!(first)), json!("keep")),
        );
        if cancel {
            k.cancel_tree(&k.administrator(), "auto").unwrap();
        }
        tool_reply(
            &mut k,
            &c,
            FileMessage::success(Some(json!(last)), json!("second")),
        );
        assert!(k.continuations.is_empty() && k.models.is_empty());
        drain(&mut k);
        let rows: Vec<_> = k
            .index
            .messages
            .iter()
            .filter(|r| r.role == "result" && (r.request_id == first || r.request_id == last))
            .collect();
        assert_eq!(rows.len(), if cancel { 1 } else { 2 });
        assert_eq!(rows[0].request_id, first);
        if !cancel {
            let reply = k.transport.test_replies[&admin.connection_id]
                .try_recv()
                .unwrap()
                .result
                .unwrap();
            assert_eq!(reply["tool_results"][1]["result"], "second");
            assert!(
                k.broker.results[&("kernel".into(), "auto".into())]
                    .get("result")
                    .is_none()
            );
            assert!(
                k.sessions
                    .events
                    .iter()
                    .all(|e| !e.data.to_string().contains("second"))
            );
        }
    }
}

#[test]
fn local_batch_failure_reports_loss_without_interrupting_inference() {
    let temp = Temp::new();
    let (mut k, _, _, b, c) = model_tools(&temp);
    let (first, last) = tool_pair(&mut k, &b, &c, true);
    tool_reply(
        &mut k,
        &b,
        FileMessage::success(Some(json!(first)), json!("keep")),
    );
    let blocked = paths::live_dir(&k.fs_root, &c, &last);
    fs::create_dir_all(blocked.parent().unwrap()).unwrap();
    fs::write(&blocked, b"not a directory").unwrap();
    tool_reply(
        &mut k,
        &c,
        FileMessage::success(Some(json!(last)), json!("second")),
    );
    assert_eq!(k.models.len(), 1);
    drain(&mut k);
    assert!(k.sessions.events.iter().any(|e| e.kind == "archive.failed"));
    assert!(k.continuations.contains_key("auto"));
    assert!(k.broker.inflight.is_empty());
}

#[test]
fn provider_completion_and_model_worker_share_one_output_record() {
    let temp = Temp::new();
    let mut k = runtime(&temp);
    let provider = process(&mut k, "provider", json!([]));
    k.provider = provider.clone();
    let admin = k.administrator();
    k.model_request(
        &admin,
        Some(json!(1)),
        &json!("question"),
        Some("turn".into()),
        None,
    )
    .unwrap();
    let id = k.drive.book.grant(0, None).unwrap();
    let (reply, completion) = std::sync::mpsc::channel();
    k.submit_model_call(crate::scheduler::model_core::provider::Request {
        id: id.clone(),
        params: json!({"body":"question"}),
        reply,
    });
    let child = k.broker.inflight.keys().next().unwrap().clone();
    let answer = json!({"type":"model_turn","blocks":[{"type":"text","text":"answer"}]});
    tool_reply(
        &mut k,
        &provider,
        FileMessage::success(Some(json!(child)), answer.clone()),
    );
    assert_eq!(completion.try_recv().unwrap().unwrap(), answer);
    let (reply, late) = std::sync::mpsc::channel();
    k.submit_model_call(crate::scheduler::model_core::provider::Request {
        id: id.clone(),
        params: json!({}),
        reply,
    });
    assert!(late.try_recv().unwrap().is_err());
    assert!(k.broker.inflight.is_empty());
    drain(&mut k);
    let output: Vec<_> = k
        .index
        .messages
        .iter()
        .filter(|m| m.role == "result")
        .collect();
    assert_eq!(output.len(), 1);
    assert_eq!(output[0].producer_kind, "model");
    for request in [id, child] {
        let row = k
            .index
            .requests
            .iter()
            .find(|r| r.request_id == request)
            .unwrap();
        assert_eq!(row.output_record_id.as_deref(), Some(output[0].id.as_str()));
    }
}
