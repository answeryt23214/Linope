use crate::{
    communication::identity::Identity,
    environment::{file_io::FileDoor, filesystem::FilesystemView},
    file_system::message::FileMessage,
    resource::compile::{InstanceStamp, compile_stamped, entity_key_for_instance},
    runtime::KernelRuntime,
    test_support::Temp,
};
use serde_json::{Value, json};
use std::path::Path;

fn kernel(temp: &Temp) -> KernelRuntime {
    let mut kernel = KernelRuntime::open(temp.0.clone(), temp.0.clone()).unwrap();
    kernel.policies.sandbox_available = true;
    let mut policy = kernel.policies.ceiling.clone();
    policy.id = "test-sandbox".into();
    kernel.policies.install(policy).unwrap();
    kernel
}
fn identity(kernel: &KernelRuntime, launched: &Value) -> Identity {
    Identity {
        connection_id: "test".into(),
        role: "capability".into(),
        instance_id: launched["instance_id"].as_str().unwrap().into(),
        pid: launched["pid"].as_i64().unwrap(),
        generation: launched["generation"].as_u64().unwrap(),
        epoch: kernel.epoch.clone(),
    }
}
fn launch(kernel: &mut KernelRuntime, capability: &str, resources: Value) -> Value {
    kernel
        .launch_record(&json!({"capability": capability, "resources": resources}))
        .unwrap()
}
fn memory(alias: &str, scope: &str, operations: &[&str], share: bool) -> Value {
    json!({
        "kind": "memory",
        "alias": alias,
        "identity": {"scope": scope},
        "operations": operations,
        "share": share,
    })
}
fn handle_of(launched: &Value, alias: &str) -> String {
    launched["view"]["resources"]
        .as_array()
        .unwrap()
        .iter()
        .find(|item| item["alias"] == alias)
        .unwrap()["handle"]
        .as_str()
        .unwrap()
        .into()
}
fn operate(
    kernel: &mut KernelRuntime,
    caller: &Identity,
    handle: &str,
    operation: &str,
    arguments: Value,
) -> Result<Value, crate::KernelError> {
    kernel.dispatch(
        caller,
        &FileMessage::request(
            json!(1),
            "resource.operate",
            json!({"handle": handle, "operation": operation, "arguments": arguments}),
        ),
    )
}

#[test]
fn private_views_reject_guessed_handles_and_foreign_operations() {
    let temp = Temp::new();
    let mut kernel = kernel(&temp);
    let first = launch(
        &mut kernel,
        "a",
        json!([memory("notes", "alpha", &["read", "append"], false)]),
    );
    let second = launch(
        &mut kernel,
        "b",
        json!([memory("notes", "beta", &["read", "append"], false)]),
    );
    let a = identity(&kernel, &first);
    let b = identity(&kernel, &second);
    let a_handle = handle_of(&first, "notes");
    let b_handle = handle_of(&second, "notes");
    let b_list = kernel
        .dispatch(
            &b,
            &FileMessage::request(json!(4), "resource.list", json!({})),
        )
        .unwrap()
        .to_string();
    assert!(!b_list.contains(&a_handle));
    assert_ne!(a_handle, b_handle);
    operate(
        &mut kernel,
        &a,
        &a_handle,
        "append",
        json!({"text": "only a"}),
    )
    .unwrap();
    let denied = operate(&mut kernel, &a, &b_handle, "read", json!({})).unwrap_err();
    assert_eq!(denied.code, "PermissionError");
    let listed = kernel
        .dispatch(
            &a,
            &FileMessage::request(json!(2), "resource.list", json!({})),
        )
        .unwrap();
    let text = listed.to_string();
    assert!(!text.contains(&b_handle));
    assert!(!text.contains("beta"));
    let mut impostor = a.clone();
    impostor.pid = 999_999;
    assert!(operate(&mut kernel, &impostor, &a_handle, "read", json!({})).is_err());
    impostor = a.clone();
    impostor.epoch = "stale".into();
    assert!(
        kernel
            .dispatch(
                &impostor,
                &FileMessage::request(json!(3), "kernel.ping", json!({}))
            )
            .is_err()
    );
}

#[test]
fn aliases_and_operation_sets_do_not_mix() {
    let temp = Temp::new();
    let mut kernel = kernel(&temp);
    let launched = launch(
        &mut kernel,
        "notes",
        json!([
            memory("left", "left", &["read"], false),
            memory("right", "right", &["read", "append"], false),
        ]),
    );
    let caller = identity(&kernel, &launched);
    let left = handle_of(&launched, "left");
    let right = handle_of(&launched, "right");
    assert!(operate(&mut kernel, &caller, &left, "append", json!({"text": "no"})).is_err());
    operate(
        &mut kernel,
        &caller,
        &right,
        "append",
        json!({"text": "yes"}),
    )
    .unwrap();
    let read = operate(&mut kernel, &caller, &left, "read", json!({})).unwrap();
    assert!(!read.to_string().contains("yes"));
}

#[test]
fn sharing_revocation_and_policy_loss_invalidate_only_the_revoked_holder() {
    let temp = Temp::new();
    let mut kernel = kernel(&temp);
    let first = launch(
        &mut kernel,
        "a",
        json!([memory("shared", "room", &["read", "append"], true)]),
    );
    let second = launch(
        &mut kernel,
        "b",
        json!([memory("shared", "room", &["read"], true)]),
    );
    let a = identity(&kernel, &first);
    let b = identity(&kernel, &second);
    let a_handle = handle_of(&first, "shared");
    let b_handle = handle_of(&second, "shared");
    operate(
        &mut kernel,
        &a,
        &a_handle,
        "append",
        json!({"text": "shared"}),
    )
    .unwrap();
    assert!(operate(&mut kernel, &b, &b_handle, "append", json!({"text": "no"})).is_err());
    operate(&mut kernel, &b, &b_handle, "read", json!({})).unwrap();
    kernel.pool.revoke(&a_handle).unwrap();
    assert!(
        !kernel
            .pool
            .grants_for(a.pid)
            .unwrap()
            .iter()
            .any(|g| g.handle == a_handle)
    );
    assert!(
        kernel
            .pool
            .grants_for(b.pid)
            .unwrap()
            .iter()
            .any(|g| g.handle == b_handle)
    );
    assert!(operate(&mut kernel, &a, &a_handle, "read", json!({})).is_err());
    operate(&mut kernel, &b, &b_handle, "read", json!({})).unwrap();
}

#[test]
fn sandbox_cannot_widen_the_ceiling_or_grant_while_unavailable() {
    let temp = Temp::new();
    let mut kernel = KernelRuntime::open(temp.0.clone(), temp.0.clone()).unwrap();
    let mut wide = kernel.policies.ceiling.clone();
    wide.resources.push(crate::resource::policy::RangeResource {
        kind: "file".into(),
        alias: "elsewhere".into(),
        operations: vec!["read".into(), "write".into()],
        share: false,
        constraints: json!({"roots": ["C:/outside"]})
            .as_object()
            .cloned()
            .unwrap(),
    });
    assert!(kernel.policies.install(wide).is_err());
    kernel.policies.sandbox_available = true;
    let mut policy = kernel.policies.ceiling.clone();
    policy.id = "ok".into();
    let version = kernel.policies.install(policy).unwrap();
    assert!(version >= 1);
    kernel.policies.sandbox_available = false;
    assert!(
        kernel
            .policies
            .install(kernel.policies.ceiling.clone())
            .is_err()
    );
    assert!(
        kernel
            .launch_record(&json!({"capability": "late", "resources": [memory("notes", "late", &["read"], false)]}))
            .is_err()
    );
}

#[test]
fn the_same_directory_is_shared_or_refused_and_control_files_stay_hidden() {
    let temp = Temp::new();
    let mut kernel = kernel(&temp);
    let root = temp.0.to_string_lossy().into_owned();
    let file = json!({
        "kind": "file",
        "alias": "workspace",
        "identity": {"root": root},
        "operations": ["read", "write", "list", "stat", "mkdir"],
        "constraints": {"roots": [root]},
        "share": false,
    });
    launch(&mut kernel, "owner", json!([file.clone()]));
    assert!(
        kernel
            .launch_record(&json!({"capability": "other", "resources": [file]}))
            .is_err()
    );
    std::fs::write(temp.0.join(".linope/secret-ledger"), "hidden").unwrap();
    let view = FilesystemView::local(&temp.0, "danger-full-access").unwrap();
    let door = FileDoor { filesystem: &view };
    let denied = door
        .open_managed(".linope/secret-ledger", false, Some(&temp.0), &temp.0)
        .unwrap_err();
    assert_eq!(denied.code, "PermissionError");
    let outside = door.open_managed("../outside", false, Some(&temp.0), &temp.0);
    assert!(outside.is_err());
}

#[test]
fn private_resource_keys_include_the_instance_generation() {
    let identity = json!({"scope": "chat"}).as_object().cloned().unwrap();
    let first = entity_key_for_instance("memory", &identity, Some(7), "inst", 1);
    let second = entity_key_for_instance("memory", &identity, Some(7), "inst", 2);
    let reused = entity_key_for_instance("memory", &identity, Some(8), "inst", 1);
    assert_ne!(first, second);
    assert_ne!(first, reused);
    let declaration = serde_json::from_value(json!({
        "capability": "a",
        "resources": [{"kind": "memory", "alias": "notes", "identity": {"scope": "chat"}, "operations": ["read"]}]
    }))
    .unwrap();
    let registry = crate::resource::pool::ResourcePool::default().registry;
    let one = compile_stamped(
        &declaration,
        7,
        &[],
        &registry,
        &InstanceStamp {
            instance_id: "inst".into(),
            generation: 1,
            policy_version: 1,
        },
    )
    .unwrap();
    let two = compile_stamped(
        &declaration,
        7,
        &[],
        &registry,
        &InstanceStamp {
            instance_id: "inst".into(),
            generation: 2,
            policy_version: 1,
        },
    )
    .unwrap();
    assert_ne!(one[0].resource_id, two[0].resource_id);
    let _ = Path::new(".");
}

#[test]
fn symlink_targets_are_not_treated_as_authorized_files() {
    let temp = Temp::new();
    let target = temp.0.join("inside.txt");
    std::fs::write(&target, "inside").unwrap();
    let link = temp.0.join("link.txt");
    #[cfg(windows)]
    let created = std::os::windows::fs::symlink_file(&target, &link);
    #[cfg(not(windows))]
    let created = std::os::unix::fs::symlink(&target, &link);
    if created.is_ok() {
        let view = FilesystemView::local(&temp.0, "workspace-write").unwrap();
        let door = FileDoor { filesystem: &view };
        let error = door
            .open_managed("link.txt", false, Some(&temp.0), &temp.0)
            .unwrap_err();
        assert!(
            error.message.contains("symlink") || error.message.contains("reparse"),
            "{}",
            error.message
        );
    }
}

fn manage(kernel: &mut KernelRuntime, text: &str) -> crate::Result<Value> {
    kernel.dispatch(
        &kernel.administrator(),
        &FileMessage::request(json!(1), "command.execute", json!({"text":text})),
    )
}
fn memory_process(kernel: &mut KernelRuntime, grant: Value) -> (Identity, String) {
    let record = launch(kernel, "demo", json!([grant]));
    let owner = identity(kernel, &record);
    kernel.instances.get_mut(&owner.instance_id).unwrap().ready = true;
    (owner, handle_of(&record, "notes"))
}

#[test]
fn restarted_pid_does_not_recover_old_memory_grants_or_service_membership() {
    let temp = Temp::new();
    std::fs::write(temp.0.join("rules.md"), "private content").unwrap();
    let mut old = kernel(&temp);
    manage(&mut old, "memory backend local --path test-memory").unwrap();
    let private = memory("notes", "chat", &["read", "append"], false);
    let (a, handle_a) = memory_process(&mut old, private.clone());
    assert_eq!(a.pid, 1);
    manage(&mut old, "load tool 1 fe -- rules.md").unwrap();
    assert_eq!(
        manage(&mut old, "show 1").unwrap()["system"],
        "private content"
    );
    manage(&mut old, "service start 1").unwrap();
    let previous = old.epoch.clone();
    let old_trace = manage(&mut old, "trace 1").unwrap();
    assert_eq!(old_trace[0]["activity"], "memory.loaded");
    assert!(!old_trace.to_string().contains("private content"));
    let log = crate::trace::journal::Journal::new(temp.0.join(".linope/activity.jsonl"));
    log.append(old_trace[0].as_object().unwrap().clone())
        .unwrap();
    drop(old);
    let mut new = kernel(&temp);
    let (b, handle_b) = memory_process(&mut new, private);
    assert_eq!(b.pid, 1);
    assert_ne!(a.instance_id, b.instance_id);
    assert!(operate(&mut new, &a, &handle_a, "read", json!({})).is_err());
    assert!(operate(&mut new, &b, &handle_a, "read", json!({})).is_err());
    assert_eq!(
        operate(&mut new, &b, &handle_b, "read", json!({})).unwrap()["system"],
        ""
    );
    assert!(manage(&mut new, "service load 1 -- stale").is_err());
    assert_eq!(manage(&mut new, "trace 1").unwrap(), json!([]));
    let stale = FileMessage::request(
        json!(2),
        "command.execute",
        json!({"text":"process stop 1","expected_epoch":previous}),
    );
    assert!(new.dispatch(&new.administrator(), &stale).is_err());
    assert_eq!(manage(&mut new, "show 1").unwrap()["items"], json!([]));
}
#[test]
fn invalid_grants_and_revoked_file_access_leave_system_memory_intact() {
    let temp = Temp::new();
    std::fs::write(temp.0.join("rules.md"), "original").unwrap();
    for (ops, space, shared) in [
        (vec!["read"], "system", false),
        (vec!["append"], "system", false),
        (vec!["read", "append"], "message", false),
        (vec!["read", "append"], "system", true),
    ] {
        let mut k = kernel(&temp);
        let mut claim = memory("notes", "chat", &ops, shared);
        claim["call_params"] = json!({"space":space});
        memory_process(&mut k, claim);
        assert!(manage(&mut k, "load tool 1 forever -- rules.md").is_err());
        assert!(!k.sessions.events.iter().any(|e| e.kind == "memory.loaded"));
    }
    let mut k = kernel(&temp);
    memory_process(&mut k, memory("notes", "chat", &["read", "append"], false));
    manage(&mut k, "load tool 1 forever -- rules.md").unwrap();
    std::fs::write(temp.0.join("rules.md"), "forbidden replacement").unwrap();
    k.policies
        .installed
        .as_mut()
        .unwrap()
        .resources
        .retain(|r| r.kind != "file");
    assert!(manage(&mut k, "load tool 1 fe -- rules.md !").is_err());
    assert_eq!(manage(&mut k, "show 1").unwrap()["system"], "original");
}

#[test]
fn failed_native_spawn_rolls_back_the_reservation() {
    let temp = Temp::new();
    let mut k = kernel(&temp);
    let result = k.launch_host(
        &temp.0,
        "broken",
        &["./nonexistent-program".into()],
        json!([memory("notes", "chat", &["read", "append"], false)]),
    );
    assert!(result.is_err());
    assert!(k.instances.is_empty() && k.book.records.is_empty() && k.pool.all_grants().is_empty());
    assert!(k.credentials.is_empty() && k.children.is_empty());
    let next = launch(&mut k, "next", json!([]));
    assert_eq!(next["pid"], 2);
    k.instances
        .get_mut(next["instance_id"].as_str().unwrap())
        .unwrap()
        .ready = true;
    k.stop(&k.administrator(), &next).unwrap();
    assert!(k.pool.grants_for(2).is_err());
}

#[test]
fn a_disabled_plugin_is_refused_before_it_starts_and_its_text_is_filtered() {
    let temp = Temp::new();
    let mut kernel = kernel(&temp);
    kernel.disable_plugin("tools.secret", "策略禁用").unwrap();
    let refused = kernel.launch_record(&json!({"capability": "tools.secret", "resources": []}));
    let Err(refused) = refused else {
        panic!("disabled plugin must not start");
    };
    assert!(refused.message.contains("不能使用插件 tools.secret"));
    assert!(refused.message.contains("本次调用未执行"));
    assert!(kernel.instances.is_empty());
    let mut body = json!({"messages": [
        {"role": "user", "content": "keep"},
        {"role": "tool", "name": "tools.secret", "tool_call_id": "call-1", "content": "hidden body"},
        {"role": "system", "content": "system stays"}
    ], "tools": [{"name": "tools.secret"}, {"name": "tools.read"}]});
    crate::resource::access::filter_model_input(&mut body, &kernel.policies.disabled);
    assert_eq!(body["messages"][0]["content"], "keep");
    assert_eq!(body["messages"][1]["content"], "结果已隔离");
    assert_eq!(body["messages"][1]["tool_call_id"], "call-1");
    assert_eq!(body["messages"][2]["content"], "system stays");
    assert_eq!(body["tools"].as_array().unwrap().len(), 1);
    assert_eq!(body["tools"][0]["name"], "tools.read");
}

#[test]
fn stop_is_bound_to_a_single_live_instance_and_private_memory_survives_policy_loss() {
    let temp = Temp::new();
    let mut k = kernel(&temp);
    let b = launch(
        &mut k,
        "b",
        json!([memory("private", "b", &["read"], false)]),
    );
    let c = launch(&mut k, "c", json!([]));
    let a = launch(
        &mut k,
        "a",
        json!([
            {"kind":"process","identity":{"id":b["instance_id"]},"alias":"stopper","operations":["stop"]},
            memory("private","a",&["read"],false)
        ]),
    );
    let actor = identity(&k, &a);
    let handle = handle_of(&a, "stopper");
    let private = handle_of(&a, "private");
    assert!(operate(&mut k, &actor, &handle_of(&b, "private"), "read", json!({})).is_err());
    assert!(operate(&mut k, &actor, &handle, "stop", c.clone()).is_err());
    assert!(k.stop_external(&actor, &c).is_err());
    let started = k.book.records[&b["pid"].as_i64().unwrap()].started.clone();
    operate(
        &mut k,
        &actor,
        &handle,
        "stop",
        json!({"instance_id":b["instance_id"],"started":started}),
    )
    .unwrap();
    let replacement = launch(&mut k, "b", json!([]));
    assert!(k.stop_external(&actor, &replacement).is_err());
    assert!(operate(&mut k, &actor, &handle, "stop", replacement).is_err());
    k.suspend_provider().unwrap();
    assert!(k.pool.authorize(&handle, actor.pid).is_err());
    operate(&mut k, &actor, &private, "read", json!({})).unwrap();
}

#[test]
fn memory_pointer_checks_the_record_class_even_if_address_is_forged() {
    let temp = Temp::new();
    let mut k = kernel(&temp);
    let launched = launch(
        &mut k,
        "reader",
        json!([memory("memory", "chat", &["read", "append"], false)]),
    );
    let who = identity(&k, &launched);
    let mut grants = k.pool.grants_for(who.pid).unwrap().to_vec();
    crate::scheduler::access::remember(&mut k.pool, &grants, "tool", "private artifact", "")
        .unwrap()
        .unwrap();
    let page = crate::scheduler::access::memory_contents(&mut k.pool, &grants, "artifact")
        .unwrap()
        .unwrap();
    let real = page["items"][0]["real"].as_str().unwrap().to_owned();
    let mut pointer = crate::scheduler::memory_space::ContextRef {
        resource_id: grants[0].resource_id.clone(),
        real_record_id: real,
        version: 1,
        address: "message/0".into(),
        pid: who.pid,
        instance_id: who.instance_id,
        task_id: String::new(),
        request_id: String::new(),
        content: String::new(),
    };
    use crate::scheduler::access::read_pointer;
    assert_eq!(
        read_pointer(&mut k.pool, &grants, &pointer, None).unwrap()["content"],
        "private artifact"
    );
    grants[0]
        .call_params
        .insert("space".into(), json!("message"));
    assert!(read_pointer(&mut k.pool, &grants, &pointer, None).is_err());
    pointer.version = 99;
    pointer.address = "chat/artifact/0".into();
    assert!(read_pointer(&mut k.pool, &grants, &pointer, Some("archived")).is_err());
}
