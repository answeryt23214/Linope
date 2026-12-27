//! Behavioral baseline for the JSON-RPC methods on KernelRuntime::dispatch.
use crate::{
    communication::identity::Identity, file_system::message::FileMessage, runtime::KernelRuntime,
    test_support::Temp,
};
use serde_json::{Value, json};

const METHODS: [&str; 32] = [
    "secrets.set",
    "session.close",
    "command.execute",
    "process.init",
    "process.ready",
    "process.progress",
    "kernel.ping",
    "kernel.snapshot",
    "kernel.events",
    "kernel.ask",
    "kernel.pollAnswer",
    "kernel.answer",
    "kernel.cancel",
    "kernel.stop",
    "policy.install",
    "policy.show",
    "policy.changed",
    "resource.request",
    "process.resolve",
    "process.list",
    "process.show",
    "process.launch",
    "process.stop",
    "resource.list",
    "resource.operate",
    "context.search",
    "context.read",
    "capability.list",
    "terminal.open",
    "terminal.read",
    "terminal.send",
    "terminal.close",
];

fn ready(temp: &Temp) -> KernelRuntime {
    let mut kernel = KernelRuntime::open(temp.0.clone(), temp.0.clone()).unwrap();
    kernel.policies.sandbox_available = true;
    let mut policy = kernel.policies.ceiling.clone();
    policy.id = "sandbox".into();
    kernel.policies.install(policy).unwrap();
    kernel
}

fn message(method: &str, params: Value) -> FileMessage {
    FileMessage::request(json!(1), method, params)
}

fn unrecognized(error: &crate::KernelError, method: &str) -> bool {
    error.message == format!("Operation is not authorized: {method}")
}

#[test]
fn dispatch_recognizes_every_rpc_method() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let admin = kernel.administrator();
    let capability = Identity {
        connection_id: "cap".into(),
        role: "capability".into(),
        instance_id: "missing".into(),
        pid: 1,
        generation: 1,
        epoch: kernel.epoch.clone(),
    };
    for method in METHODS {
        let caller = if matches!(
            method,
            "process.init"
                | "process.ready"
                | "process.progress"
                | "process.resolve"
                | "policy.changed"
                | "resource.request"
        ) {
            &capability
        } else {
            &admin
        };
        let mut request = message(method, json!({}));
        if method == "session.close" {
            request.id = None;
        }
        if method == "secrets.set" {
            request.params = json!({"name": "TOKEN", "value": "secret"});
        }
        if method == "process.launch" {
            request.params = json!({"capability": "baseline", "command": [], "resources": []});
        }
        match kernel.dispatch(caller, &request) {
            Ok(_) => {}
            Err(error) => assert!(
                !unrecognized(&error, method),
                "{method} fell through dispatch: {}",
                error.message
            ),
        }
    }
    let unknown = kernel
        .dispatch(&admin, &message("kernel.missing", json!({})))
        .unwrap_err();
    assert!(unrecognized(&unknown, "kernel.missing"));
    assert_eq!(METHODS.len(), 32);
    assert!(
        kernel
            .dispatch(
                &capability,
                &message("context.search", json!({"view":"diagnostic"})),
            )
            .is_err()
    );
    let diagnostic = kernel
        .dispatch(
            &admin,
            &message("context.search", json!({"view":"diagnostic","limit":10})),
        )
        .unwrap();
    assert_eq!(diagnostic["view"], "diagnostic");
}

#[test]
fn stale_credentials_wrong_epochs_and_plugin_admin_calls_are_rejected() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let launched = kernel
        .launch_record(&json!({"capability": "peer", "resources": []}))
        .unwrap();
    let credential = launched["credential"].as_str().unwrap().to_string();
    assert!(
        kernel
            .hello(&FileMessage::request(
                json!(1),
                "hello",
                json!({"protocol": 2, "role": "capability", "credential": credential}),
            ))
            .is_ok()
    );
    let reused = kernel.hello(&FileMessage::request(
        json!(2),
        "hello",
        json!({"protocol": 2, "role": "capability", "credential": credential}),
    ));
    let Err(reused) = reused else {
        panic!("a consumed credential must be rejected");
    };
    assert!(reused.message.contains("credential"));

    let stale = Identity {
        connection_id: String::new(),
        role: "capability".into(),
        instance_id: launched["instance_id"].as_str().unwrap().into(),
        pid: launched["pid"].as_i64().unwrap(),
        generation: launched["generation"].as_u64().unwrap(),
        epoch: "expired-epoch".into(),
    };
    let token = kernel.issue_credential(stale.clone());
    let mismatched = kernel.hello(&FileMessage::request(
        json!(3),
        "hello",
        json!({"protocol": 2, "role": "capability", "credential": token}),
    ));
    let Err(mismatched) = mismatched else {
        panic!("a credential from another epoch must be rejected");
    };
    assert!(mismatched.message.contains("credential"));

    let mut wrong_epoch = stale.clone();
    wrong_epoch.epoch = "other-epoch".into();
    let rejected = kernel
        .dispatch(&wrong_epoch, &message("kernel.ping", json!({})))
        .unwrap_err();
    assert!(rejected.message.contains("epoch"));

    let plugin = Identity {
        connection_id: "plug".into(),
        role: "plugin".into(),
        instance_id: stale.instance_id.clone(),
        pid: stale.pid,
        generation: stale.generation,
        epoch: kernel.epoch.clone(),
    };
    let blocked = kernel
        .dispatch(
            &plugin,
            &message("secrets.set", json!({"name": "TOKEN", "value": "x"})),
        )
        .unwrap_err();
    assert!(blocked.message.contains("management"));
    assert_eq!(
        kernel
            .dispatch(&plugin, &message("kernel.ping", json!({})))
            .unwrap()["pong"],
        true
    );
}

#[test]
fn empty_launch_records_only_and_a_failed_host_rolls_back() {
    let temp = Temp::new();
    let mut kernel = ready(&temp);
    let admin = kernel.administrator();
    let recorded = kernel
        .dispatch(
            &admin,
            &message(
                "process.launch",
                json!({"capability": "record-only", "command": [], "resources": []}),
            ),
        )
        .unwrap();
    let recorded_id = recorded["instance_id"].as_str().unwrap().to_string();
    assert!(kernel.instances.contains_key(&recorded_id));
    assert!(!kernel.children.contains_key(&recorded_id));
    assert!(
        kernel
            .credentials
            .contains_key(recorded["credential"].as_str().unwrap())
    );

    let host = if cfg!(windows) {
        json!(["C:\\Windows\\System32\\cmd.exe", "/c", "exit"])
    } else {
        json!(["/bin/true"])
    };
    let started = kernel
        .dispatch(
            &admin,
            &message(
                "process.launch",
                json!({"capability": "host", "command": host, "resources": []}),
            ),
        )
        .unwrap();
    let started_id = started["instance_id"].as_str().unwrap().to_string();
    assert!(kernel.children.contains_key(&started_id));
    assert_ne!(recorded_id, started_id);

    let instances = kernel.instances.len();
    let credentials = kernel.credentials.len();
    let records = kernel.book.records.len();
    let missing = if cfg!(windows) {
        json!(["C:\\no\\such\\linope-missing.exe"])
    } else {
        json!(["/no/such/linope-missing"])
    };
    let failed = kernel
        .dispatch(
            &admin,
            &message(
                "process.launch",
                json!({"capability": "missing-host", "command": missing, "resources": []}),
            ),
        )
        .unwrap_err();
    assert!(!failed.message.is_empty());
    assert_eq!(kernel.instances.len(), instances);
    assert_eq!(kernel.credentials.len(), credentials);
    assert_eq!(kernel.book.records.len(), records);
    assert!(
        !kernel
            .instances
            .values()
            .any(|instance| instance.capability == "missing-host")
    );
    assert!(!kernel.children.values().any(|child| child.id() == 0));
    kernel
        .stop(&admin, &json!({"instance_id": recorded_id}))
        .unwrap();
    kernel
        .stop(&admin, &json!({"instance_id": started_id}))
        .unwrap();
}
