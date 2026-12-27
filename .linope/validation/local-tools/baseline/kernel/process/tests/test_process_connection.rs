use crate::{
    file_system::message::FileMessage, process::process_manager::launcher::resolve_program,
    runtime::KernelRuntime, test_support::Temp,
};
use serde_json::json;

fn ready(temp: &Temp) -> KernelRuntime {
    let mut kernel = KernelRuntime::open(temp.0.clone(), temp.0.clone()).unwrap();
    kernel.policies.sandbox_available = true;
    let mut policy = kernel.policies.ceiling.clone();
    policy.id = "sandbox".into();
    kernel.policies.install(policy).unwrap();
    kernel
}

#[test]
fn failed_activation_leaves_no_lease_handle_or_record() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let error = kernel
        .launch_record(&json!({
            "capability": "broken",
            "resources": [{"kind": "unknown", "identity": {}, "operations": ["read"]}]
        }))
        .unwrap_err();
    assert!(!error.message.is_empty());
    assert!(kernel.book.records.is_empty());
    assert!(kernel.pool.all_grants().is_empty());
    assert!(kernel.instances.is_empty());
}

#[test]
fn stopping_one_peer_leaves_the_other_and_cancel_does_not_stop_it() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let resource = json!({
        "kind": "process",
        "alias": "self",
        "identity": {"id": "self"},
        "operations": ["view", "stop"]
    });
    let first = kernel
        .launch_record(&json!({"capability": "a", "resources": [resource.clone()]}))
        .unwrap();
    let second = kernel
        .launch_record(&json!({"capability": "b", "resources": [resource]}))
        .unwrap();
    let admin = crate::communication::identity::Identity {
        connection_id: "admin".into(),
        role: "admin".into(),
        instance_id: "kernel".into(),
        pid: 0,
        generation: 0,
        epoch: kernel.epoch.clone(),
    };
    kernel
        .dispatch(
            &admin,
            &FileMessage::request(json!(1), "kernel.cancel", json!({"request_id": "turn-1"})),
        )
        .unwrap();
    assert!(
        kernel
            .instances
            .contains_key(second["instance_id"].as_str().unwrap())
    );
    kernel
        .dispatch(
            &admin,
            &FileMessage::request(
                json!(2),
                "process.stop",
                json!({"instance_id": first["instance_id"].as_str().unwrap()}),
            ),
        )
        .unwrap();
    assert!(
        !kernel
            .instances
            .contains_key(first["instance_id"].as_str().unwrap())
    );
    assert!(
        kernel
            .instances
            .contains_key(second["instance_id"].as_str().unwrap())
    );
    let target = second["instance_id"].as_str().unwrap();
    kernel.broker.begin(target).unwrap();
    let again = kernel.broker.begin(target).unwrap_err();
    assert!(again.message.contains("Reentrant"));
}

#[test]
fn a_program_name_is_resolved_without_joining_a_shell() {
    let found = resolve_program("cargo", Path::new(".")).unwrap();
    assert!(found.is_file());
    assert!(!found.to_string_lossy().contains("cargo cargo"));
}

use std::path::Path;

#[test]
fn pid_restarts_but_instance_and_credentials_do_not() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let spec = json!({"capability":"demo","resources":[]});
    assert!(
        kernel
            .launch_record(&json!({"capability":"demo","pid":1}))
            .is_err()
    );
    let a = kernel.launch_record(&spec).unwrap();
    assert_eq!(a["pid"], 1);
    kernel.stop(&kernel.administrator(), &a).unwrap();
    assert!(kernel.credentials.is_empty());
    assert_eq!(kernel.launch_record(&spec).unwrap()["pid"], 2);
    drop(kernel);
    let mut next = ready(&temp);
    let b = next.launch_record(&spec).unwrap();
    assert_eq!(b["pid"], 1);
    assert_ne!(a["instance_id"], b["instance_id"]);
    assert_ne!(a["epoch"], b["epoch"]);
    assert!(next.stop(&next.administrator(), &a).is_err());
    assert_eq!(next.instances.len(), 1);
}
