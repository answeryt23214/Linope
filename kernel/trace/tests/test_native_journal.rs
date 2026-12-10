use super::{
    activity::ActivityLog,
    journal::{Journal, journal_beside, journal_path},
};
use serde_json::json;

#[test]
fn journal_preserves_lines_and_activity_reuse_drops_only_target_pid() {
    let folder = std::env::temp_dir().join(format!(
        "linope-journal-{}",
        crate::resource::lease::random_hex(16)
    ));
    let journal = Journal::new(journal_path(&folder));
    assert!(journal.rows().unwrap().is_empty());
    journal
        .append(
            json!({"kind":"line","text":"show 41","time":"fixed"})
                .as_object()
                .unwrap()
                .clone(),
        )
        .unwrap();
    journal
        .append(
            json!({"kind":"model","pid":41,"text":"你好😀\nanswer"})
                .as_object()
                .unwrap()
                .clone(),
        )
        .unwrap();
    let rows = journal.rows().unwrap();
    assert_eq!(rows[0]["time"], "fixed");
    assert!(!rows[0].contains_key("pid"));
    assert_eq!(rows[1]["text"], "你好😀\nanswer");
    assert_eq!(
        journal_beside(&folder.join(".linope/processes.json")),
        journal.path
    );
    let activity = ActivityLog {
        path: folder.join(".linope/activity.jsonl"),
    };
    activity.append(41, "self", "", "").unwrap();
    activity.append(42, "with", "41", "task").unwrap();
    activity.append(41, "closed", "", "").unwrap();
    assert_eq!(activity.latest(41).unwrap().unwrap()["activity"], "closed");
    activity.forget(41).unwrap();
    assert!(activity.for_process(41).unwrap().is_empty());
    assert_eq!(activity.for_process(42).unwrap()[0]["with"], "41");
    std::fs::remove_dir_all(folder).unwrap();
}

#[test]
fn offline_log_filters_a_pid_and_reports_missing_journals() {
    let folder = crate::test_support::Temp::new();
    let mut runtime = crate::command::runtime::KernelRuntime::new(
        folder.0.clone(),
        folder.0.clone(),
        std::sync::Arc::new(crate::command::events::NullEventSink),
    )
    .unwrap();
    assert_eq!(
        runtime.execute("log").unwrap_err().code,
        "FileNotFoundError"
    );
    runtime.journal(json!({"kind":"line","text":"list"}));
    runtime.journal(json!({"kind":"model","pid":7,"text":"A"}));
    runtime.journal(json!({"kind":"model","pid":8,"text":"B"}));
    assert_eq!(runtime.execute("log").unwrap().as_array().unwrap().len(), 3);
    assert_eq!(
        runtime.execute("log 7").unwrap().as_array().unwrap().len(),
        1
    );
    assert_eq!(runtime.execute("log 9").unwrap_err().code, "LookupError");
    assert!(runtime.execute("log nope").is_err());
}
