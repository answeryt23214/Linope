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
fn workspace_log_filters_a_pid_and_reports_missing_journals() {
    let folder = crate::test_support::Temp::new();
    let read = |pid| crate::trace::journal::read(&folder.0, pid);
    assert_eq!(read(None).unwrap_err().code, "FileNotFoundError");
    let journal = Journal::new(journal_path(&folder.0));
    for value in [
        json!({"kind":"line","text":"list"}),
        json!({"kind":"model","pid":7,"instance_id":"old-7","text":"previous"}),
        json!({"kind":"model","pid":7,"instance_id":"current-7","text":"A"}),
        json!({"kind":"model","pid":8,"text":"B"}),
    ] {
        journal.append(value.as_object().unwrap().clone()).unwrap();
    }
    assert_eq!(read(None).unwrap().as_array().unwrap().len(), 4);
    let rows = read(Some((7, "current-7"))).unwrap();
    assert_eq!(rows.as_array().unwrap().len(), 1);
    assert_eq!(rows[0]["text"], "A");
    assert_eq!(
        read(Some((9, "current-9"))).unwrap_err().code,
        "LookupError"
    );
}

#[test]
fn diagnostic_volumes_rotate_without_rewriting_closed_files() {
    let folder = crate::test_support::Temp::new();
    let root = folder.0.join(".linope/file_system");
    let log = crate::trace::journal::DiagnosticLog::open_with_limit(&root, "epoch1", 400).unwrap();
    for i in 0..40 {
        log.record(
            "debug",
            "kernel",
            "tick",
            serde_json::json!({"n": i}).as_object().unwrap().clone(),
        );
    }
    let volumes = log.volumes().unwrap();
    assert!(volumes.len() >= 3);
    let first = std::fs::read_to_string(&volumes[0]).unwrap();
    log.record(
        "error",
        "kernel",
        "after",
        serde_json::json!({}).as_object().unwrap().clone(),
    );
    assert_eq!(std::fs::read_to_string(&volumes[0]).unwrap(), first);
    let (rows, _, damaged, missing) =
        crate::trace::journal::read_range(&volumes[0], 0, 10_000, 50).unwrap();
    assert!(!rows.is_empty());
    assert!(!damaged && !missing);
}
