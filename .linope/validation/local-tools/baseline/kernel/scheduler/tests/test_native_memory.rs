use super::{access::*, memory_space::*};
use crate::process::declaration::ProcessDeclaration;
use crate::resource::{
    compile::compile_declaration,
    memory::{
        backends::{
            LocalStore, MemoryStore, SystemWrite, configured_backend, write_backend_config,
        },
        runtime::{MemoryRuntime, now},
    },
    pool::ResourcePool,
};
use serde_json::json;
use std::collections::BTreeMap;

#[test]
fn local_format_is_compatible_with_python_in_both_directions() {
    use crate::resource::memory::backends::Append;
    let fixture: serde_json::Value =
        serde_json::from_str(include_str!("python_memory_fixture.json")).unwrap();
    let temp = Temp::new();
    std::fs::create_dir_all(temp.0.join("shared")).unwrap();
    for (name, body) in fixture["files"].as_object().unwrap() {
        std::fs::write(temp.0.join("shared").join(name), body.as_str().unwrap()).unwrap();
    }
    let mut restored = LocalStore::new(&temp.0).unwrap();
    assert_eq!(
        restored
            .row("shared", "message/0")
            .unwrap()
            .unwrap()
            .content,
        "你好😀\nfirst"
    );
    assert_eq!(
        restored.system_text("shared").unwrap(),
        "policy\n\nupdated rules"
    );
    assert_eq!(restored.seq("shared").unwrap(), 7);
    let fresh = Temp::new();
    let mut written = LocalStore::new(&fresh.0).unwrap();
    let when = fixture["when"].as_str().unwrap();
    for action in fixture["actions"].as_array().unwrap() {
        if action["operation"] == "append" {
            written
                .append(
                    "shared",
                    Append {
                        scope: "chat",
                        kind: action["kind"].as_str().unwrap(),
                        content: action["content"].as_str().unwrap(),
                        row_state: action["row_state"].as_str().unwrap(),
                        when,
                        trace: None,
                    },
                )
                .unwrap();
        } else {
            written
                .write_system(
                    "shared",
                    SystemWrite {
                        scope: "chat",
                        name: action["name"].as_str().unwrap(),
                        text: action["text"].as_str().unwrap(),
                        place: action["place"].as_u64().map(|n| n as usize),
                        replace: action["replace"].as_bool().unwrap(),
                        when,
                        until: action["until"].as_str().unwrap(),
                    },
                )
                .unwrap();
        }
    }
    for (name, body) in fixture["files"].as_object().unwrap() {
        let expected: Vec<serde_json::Value> = body
            .as_str()
            .unwrap()
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        let actual: Vec<serde_json::Value> =
            std::fs::read_to_string(fresh.0.join("shared").join(name))
                .unwrap()
                .lines()
                .map(|line| serde_json::from_str(line).unwrap())
                .collect();
        assert_eq!(actual, expected, "{name}");
    }
}

#[test]
fn concurrent_appends_do_not_lose_or_reuse_addresses() {
    use crate::resource::memory::backends::Append;
    use std::sync::{Arc, Mutex};
    let runtime = Arc::new(Mutex::new(MemoryRuntime::default()));
    let workers: Vec<_> = (0..4)
        .map(|worker| {
            let runtime = runtime.clone();
            std::thread::spawn(move || {
                for index in 0..32 {
                    runtime
                        .lock()
                        .unwrap()
                        .append(
                            "shared",
                            &vec![("41".into(), vec!["message".into()])],
                            "41",
                            Append {
                                scope: "chat",
                                kind: "user",
                                content: &format!("{worker}:{index}"),
                                row_state: "",
                                when: &now(),
                                trace: None,
                            },
                        )
                        .unwrap();
                }
            })
        })
        .collect();
    for worker in workers {
        worker.join().unwrap();
    }
    let mut runtime = runtime.lock().unwrap();
    let rows = runtime.store.rows_of("shared", "message").unwrap();
    assert_eq!(rows.len(), 128);
    assert_eq!(runtime.latest_seq("shared").unwrap(), 128);
    assert_eq!(
        rows.iter()
            .map(|row| &row.real)
            .collect::<std::collections::BTreeSet<_>>()
            .len(),
        128
    );
}

struct Temp(std::path::PathBuf);
impl Temp {
    fn new() -> Self {
        Self(std::env::temp_dir().join(format!(
            "linope-rust-test-{}",
            crate::resource::lease::random_hex(16)
        )))
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
fn open(
    pool: &mut ResourcePool,
    pid: i64,
    classes: &str,
) -> Vec<crate::resource::definition::ResourceGrant> {
    let declaration: ProcessDeclaration = serde_json::from_value(json!({"capability":"test","resources":[{"kind":"memory","identity":{"scope":"chat"},"call_params":{"space":classes}}]})).unwrap();
    let compiled =
        compile_declaration(&declaration, pid, &["memory".into()], &pool.registry).unwrap();
    pool.bind(pid, "test", &compiled).unwrap()
}

#[test]
fn joining_a_shared_memory_does_not_backfill_local_addresses() {
    let mut pool = ResourcePool::default();
    let a = open(&mut pool, 41, "message");
    assert_eq!(
        remember(&mut pool, &a, "user", "first", "")
            .unwrap()
            .as_deref(),
        Some("chat/message/0")
    );
    let b = open(&mut pool, 42, "message");
    remember(&mut pool, &a, "user", "second", "").unwrap();
    let av = memory_contents(&mut pool, &a, "").unwrap().unwrap();
    let bv = memory_contents(&mut pool, &b, "").unwrap().unwrap();
    assert_eq!(av["items"][0]["address"], bv["items"][0]["address"]);
    assert_ne!(av["items"][0]["real"], bv["items"][0]["real"]);
    assert_eq!(av["items"][1]["real"], bv["items"][0]["real"]);
    assert_eq!(bv["items"][0]["content"], "second");
    let real = memory_contents(&mut pool, &b, "chat/message/0")
        .unwrap()
        .unwrap();
    assert_eq!(real["items"][0]["content"], "first");
    assert!(memory_contents(&mut pool, &b, "foreign/message/0").is_err());
}

#[test]
fn class_and_resource_authorization_happen_before_writes() {
    let mut pool = ResourcePool::default();
    let grants = open(&mut pool, 41, "artifact");
    assert_eq!(
        remember(&mut pool, &grants, "user", "no", "")
            .unwrap_err()
            .code,
        "PermissionError"
    );
    assert_eq!(latest_seq(&mut pool, &grants).unwrap(), 0);
    assert!(authorize_resource(&grants, "other-id").is_err());
    assert!(memory_contents(&mut pool, &grants, "message/0").is_err());
    remember(&mut pool, &grants, "tool", "ok", "").unwrap();
    assert_eq!(
        memory_contents(&mut pool, &grants, "artifact/0")
            .unwrap()
            .unwrap()["items"][0]["content"],
        "ok"
    );
}

#[test]
fn local_reopen_keeps_rows_but_drops_page_tables() {
    let temp = Temp::new();
    let mut first = MemoryRuntime::new(Box::new(LocalStore::new(&temp.0).unwrap()), 2);
    let holders = vec![("41".into(), vec!["message".into(), "system".into()])];
    first
        .append(
            "shared",
            &holders,
            "41",
            crate::resource::memory::backends::Append {
                scope: "chat",
                kind: "user",
                content: "retained",
                row_state: "asked",
                when: &now(),
                trace: None,
            },
        )
        .unwrap();
    first
        .write_system(
            "shared",
            &holders,
            "41",
            SystemWrite {
                scope: "chat",
                name: "role",
                text: "rules",
                place: None,
                replace: false,
                when: &now(),
                until: "",
            },
        )
        .unwrap();
    assert!(temp.0.join("shared/pages.json").is_file());
    first.release_resource("shared").unwrap();
    assert_eq!(
        first
            .store
            .row("shared", "message/0")
            .unwrap()
            .unwrap()
            .content,
        "retained"
    );
    let mut second = MemoryRuntime::new(Box::new(LocalStore::new(&temp.0).unwrap()), 2);
    assert_eq!(second.system_text("shared").unwrap(), "rules");
    let local = parse_selector("message/0", &["message".into()]).unwrap();
    assert!(
        second
            .contents("shared", "chat", "41", &local, &BTreeMap::new())
            .is_err()
    );
    let real = parse_selector("chat/message/0", &["message".into()]).unwrap();
    let rows = second
        .contents(
            "shared",
            "chat",
            "41",
            &real,
            &[("chat".into(), ("shared".into(), "chat".into()))]
                .into_iter()
                .collect(),
        )
        .unwrap();
    assert_eq!(rows[0]["content"], "retained");
    assert_eq!(second.latest_seq("shared").unwrap(), 2);
    assert!(!temp.0.join("shared/pages.json").exists());
}

#[test]
fn expiration_order_and_replacement_match_existing_storage() {
    let temp = Temp::new();
    let mut store = LocalStore::new(&temp.0).unwrap();
    exercise_prompt_sections(&mut store);
    let mut volatile = crate::resource::memory::backends::InMemoryStore::default();
    exercise_prompt_sections(&mut volatile);
    fn exercise_prompt_sections(store: &mut dyn MemoryStore) {
        let write = |store: &mut dyn MemoryStore, name, text, place, replace, until| {
            store
                .write_system(
                    "shared",
                    SystemWrite {
                        scope: "chat",
                        name,
                        text,
                        place,
                        replace,
                        when: "2026-01-01T00:00:00+00:00",
                        until,
                    },
                )
                .unwrap()
        };
        write(store, "one", "first", None, false, "");
        write(store, "two", "second", Some(1), false, "");
        write(store, "one", "updated", None, false, "");
        assert_eq!(store.system_text("shared").unwrap(), "second\n\nupdated");
        write(
            store,
            "expired",
            "old",
            Some(2),
            false,
            "2000-01-01T00:00:00+00:00",
        );
        assert_eq!(store.system_text("shared").unwrap(), "second\n\nupdated");
        assert_eq!(store.take_expired("shared")[0].name, "expired");
        assert!(store.take_expired("shared").is_empty());
    }
    let mut reopened = LocalStore::new(&temp.0).unwrap();
    assert_eq!(reopened.system_text("shared").unwrap(), "second\n\nupdated");
    reopened
        .write_system(
            "shared",
            SystemWrite {
                scope: "chat",
                name: "replace",
                text: "only",
                place: None,
                replace: true,
                until: "",
                when: "2026-01-01T00:00:00+00:00",
            },
        )
        .unwrap();
    assert_eq!(reopened.system_text("shared").unwrap(), "only");
    assert_eq!(
        reopened.row("shared", "system").unwrap().unwrap().state,
        "!"
    );
}

#[test]
fn backend_config_and_legacy_sqlite_selection() {
    let temp = Temp::new();
    assert_eq!(
        configured_backend(&temp.0).unwrap(),
        ("memory".into(), "".into())
    );
    write_backend_config("local", "chosen-folder", &temp.0).unwrap();
    assert_eq!(
        configured_backend(&temp.0).unwrap(),
        ("local".into(), "chosen-folder".into())
    );
    write_backend_config("sqlite", "old", &temp.0).unwrap();
    assert_eq!(
        configured_backend(&temp.0).unwrap(),
        ("memory".into(), "".into())
    );
}

#[test]
fn cache_eviction_does_not_change_stored_content() {
    let mut runtime = MemoryRuntime::default();
    runtime.cache_blocks = 1;
    let holders = vec![("41".into(), vec!["message".into()])];
    for value in ["one", "two", "three"] {
        runtime
            .append(
                "shared",
                &holders,
                "41",
                crate::resource::memory::backends::Append {
                    scope: "chat",
                    kind: "user",
                    content: value,
                    row_state: "",
                    when: &now(),
                    trace: None,
                },
            )
            .unwrap();
    }
    assert_eq!(runtime.cache_resident("shared"), ["message/2"]);
    let selector = parse_selector("message/0-2", &["message".into()]).unwrap();
    let rows = runtime
        .contents("shared", "chat", "41", &selector, &BTreeMap::new())
        .unwrap();
    assert_eq!(rows.len(), 3);
    assert_eq!(rows[0]["content"], "one");
    runtime.release_resource("shared").unwrap();
    assert_eq!(
        runtime
            .store
            .row("shared", "message/2")
            .unwrap()
            .unwrap()
            .content,
        "three"
    );
}

#[test]
fn budgets_count_json_separator_spaces_and_refuse_oversize() {
    let mut pool = ResourcePool::default();
    assert_eq!(
        python_spaced_json(&json!({"x":[1,2],"y":"中文"})),
        "{\"x\": [1, 2], \"y\": \"中文\"}"
    );
    assert_eq!(
        prompt_budget(&mut pool, &[], &json!({"text":"x".repeat(100)}), 10)
            .unwrap_err()
            .code,
        "ContextCapacity"
    );
}
