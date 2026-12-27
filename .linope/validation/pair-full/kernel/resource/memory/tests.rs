use super::{
    backends::{Append, LocalStore, SystemWrite, TurnWrite, read_json},
    runtime::{Holders, MemoryRuntime},
};
use crate::scheduler::memory_space::parse_selector;
use serde_json::json;
use std::{collections::BTreeMap, fs, path::PathBuf};

struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        Self(std::env::temp_dir().join(format!("linope-turn-{}", rand::random::<u128>())))
    }
    fn open(&self) -> MemoryRuntime {
        MemoryRuntime::new(Box::new(LocalStore::new(&self.0).unwrap()), 2)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
fn holders() -> Holders {
    vec![
        ("41".into(), vec!["message".into()]),
        ("42".into(), vec!["artifact".into()]),
        ("43".into(), vec!["message".into()]),
    ]
}
fn turn(epoch: &str, request: &str) -> TurnWrite<'static> {
    TurnWrite {
        scope: "chat",
        question: "question",
        answer: "answer",
        when: "2026-01-01T00:00:00Z",
        trace: super::records::TraceMeta {
            kernel_epoch: epoch.into(),
            request_id: request.into(),
            ..Default::default()
        },
    }
}
fn messages(runtime: &mut MemoryRuntime, pid: &str) -> Vec<String> {
    let selector = parse_selector("message", &["message".into()]).unwrap();
    runtime
        .contents("shared", "chat", pid, &selector, &BTreeMap::new())
        .unwrap()
        .into_iter()
        .map(|row| row["content"].as_str().unwrap().to_owned())
        .collect()
}

#[test]
fn failed_turn_does_not_publish_or_consume_addresses() {
    let temp = Temp::new();
    let mut runtime = temp.open();
    let staging = temp.0.join("shared/rows.jsonl.tmp");
    fs::create_dir_all(&staging).unwrap();
    assert!(
        runtime
            .append_turn("shared", &holders(), turn("e", "r"))
            .is_err()
    );
    assert_eq!(runtime.latest_seq("shared").unwrap(), 0);
    assert!(runtime.cache_resident("shared").is_empty());
    assert!(messages(&mut runtime, "41").is_empty());
    assert!(runtime.store.load_page("43", "shared").unwrap().is_empty());
    assert!(!temp.0.join("shared/rows.jsonl").exists());
    fs::remove_dir(&staging).unwrap();
    fs::write(&staging, b"unfinished write").unwrap();
    drop(runtime);

    let mut runtime = temp.open();
    assert_eq!(runtime.latest_seq("shared").unwrap(), 0);
    runtime
        .append_turn("shared", &holders(), turn("e", "r"))
        .unwrap();
    assert_eq!(runtime.cache_resident("shared"), ["message/0", "message/1"]);
    drop(runtime);
    assert_eq!(temp.open().latest_seq("shared").unwrap(), 2);
}

#[test]
fn failed_page_mirror_keeps_pair_and_replays_only_to_current_holders() {
    let temp = Temp::new();
    let mut runtime = temp.open();
    let mirror = temp.0.join("shared/pages.json");
    let blocked = temp.0.join("shared/pages.json.tmp");
    fs::create_dir_all(&blocked).unwrap();
    fs::write(&mirror, b"stale").unwrap();
    runtime
        .append_turn("shared", &holders(), turn("e", "r"))
        .unwrap();
    assert!(!mirror.exists());
    assert_eq!(runtime.cache_resident("shared"), ["message/0", "message/1"]);
    for pid in ["41", "43"] {
        assert_eq!(messages(&mut runtime, pid), ["question", "answer"]);
        assert_eq!(
            runtime.store.load_page(pid, "shared").unwrap()["message"],
            ["message/0", "message/1"]
        );
    }
    assert!(messages(&mut runtime, "42").is_empty());
    drop(runtime);

    let mut runtime = temp.open();
    assert_eq!(runtime.latest_seq("shared").unwrap(), 2);
    assert!(messages(&mut runtime, "41").is_empty());
    let current = vec![
        ("41".into(), vec!["artifact".into()]),
        ("43".into(), vec!["message".into()]),
        ("44".into(), vec!["message".into()]),
    ];
    let replay = || TurnWrite {
        answer: "different",
        ..turn("e", "r")
    };
    runtime.append_turn("shared", &current, replay()).unwrap();
    fs::remove_dir(&blocked).unwrap();
    runtime.append_turn("shared", &current, replay()).unwrap();
    assert_eq!(runtime.latest_seq("shared").unwrap(), 2);
    assert!(messages(&mut runtime, "41").is_empty());
    assert_eq!(messages(&mut runtime, "43"), ["question", "answer"]);
    assert_eq!(messages(&mut runtime, "44"), ["question", "answer"]);
    assert_eq!(
        read_json(&mirror).unwrap(),
        json!({
            "43":{"message":["message/0","message/1"]},
            "44":{"message":["message/0","message/1"]}
        })
    );
    runtime
        .append_turn("shared", &current, turn("next", "r"))
        .unwrap();
    runtime
        .append_turn("shared", &current, turn("next", "s"))
        .unwrap();
    drop(runtime);
    let mut runtime = temp.open();
    assert_eq!(runtime.latest_seq("shared").unwrap(), 6);
    assert_eq!(runtime.store.rows_of("shared", "message").unwrap().len(), 6);
}

#[test]
fn explicit_writes_are_not_deduped_as_turns_and_still_report_page_errors() {
    let temp = Temp::new();
    let mut runtime = temp.open();
    for kind in ["user", "model"] {
        runtime
            .append(
                "shared",
                &holders(),
                "41",
                Append {
                    scope: "chat",
                    kind,
                    content: "explicit",
                    row_state: "",
                    when: "2026-01-01T00:00:00Z",
                    trace: Some(turn("e", "r").trace),
                },
            )
            .unwrap();
    }
    drop(runtime);
    let mut runtime = temp.open();
    runtime
        .append_turn("shared", &holders(), turn("e", "r"))
        .unwrap();
    assert_eq!(messages(&mut runtime, "41"), ["question", "answer"]);
    drop(runtime);
    let mut runtime = temp.open();
    runtime
        .append_turn("shared", &holders(), turn("e", "r"))
        .unwrap();
    assert_eq!(runtime.latest_seq("shared").unwrap(), 4);
    assert_eq!(runtime.cache_resident("shared"), ["message/2", "message/3"]);
    fs::create_dir(temp.0.join("shared/pages.json.tmp")).unwrap();
    assert!(
        runtime
            .write_system(
                "shared",
                &vec![],
                "41",
                SystemWrite {
                    scope: "chat",
                    name: "role",
                    text: "must not publish",
                    place: None,
                    replace: false,
                    when: "2026-01-01T00:00:00Z",
                    until: "",
                }
            )
            .is_err()
    );
    assert_eq!(runtime.system_text("shared").unwrap(), "");
    assert_eq!(runtime.latest_seq("shared").unwrap(), 4);
}
