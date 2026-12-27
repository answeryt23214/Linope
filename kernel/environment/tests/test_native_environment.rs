use crate::{
    environment::{
        HostExecutionPolicy,
        file_io::FileDoor,
        filesystem::FilesystemView,
        host_adapter,
        identity::{IdentityDoor, copy_named_secrets},
        lifecycle, mount,
    },
    test_support::Temp,
};
use serde_json::json;

#[test]
fn file_door_enforces_roots_missing_tails_secrets_and_read_only_packages() {
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .unwrap();
    assert_eq!(
        mount::from_base(
            std::path::Path::new("unrelated"),
            std::path::Path::new("~/linope-test-missing")
        )
        .unwrap(),
        mount::canonical(&std::path::PathBuf::from(home).join("linope-test-missing")).unwrap()
    );
    let temp = Temp::new();
    let workspace = temp.0.join("workspace");
    let package = workspace.join("package");
    std::fs::create_dir_all(&package).unwrap();
    let policy = json!({"blocked_names":["id_rsa",".env"],"blocked_prefixes":[".env."],"blocked_parts":[".git"],"blocked_suffixes":[".pem"],"mode":"workspace-write","scope":"workspace","cwd":workspace,"roots":[workspace],"writable_roots":[workspace],"temp_root":std::env::temp_dir()});
    let view =
        FilesystemView::from_policy(policy, &[package.to_string_lossy().into()], 77).unwrap();
    let door = FileDoor { filesystem: &view };
    door.write_text("new/sub.txt", "hello", None).unwrap();
    assert_eq!(door.read_text("new/sub.txt", None).unwrap(), "hello");
    for path in [
        "../../outside.txt",
        ".env",
        ".env.local",
        ".git/config",
        "id_rsa",
        "secret.pem",
        "package/new.txt",
    ] {
        assert!(door.resolve(path, true, None).is_err(), "{path}");
    }
    let read_only = FilesystemView::local(&workspace, "read-only").unwrap();
    assert!(
        FileDoor {
            filesystem: &read_only
        }
        .write_text("x", "y", None)
        .is_err()
    );
    assert_eq!(
        mount::canonical(&workspace.join("missing/../new/sub.txt")).unwrap(),
        mount::canonical(&workspace.join("new/sub.txt")).unwrap()
    );
    let unrestricted = FilesystemView::local(&workspace, "danger-full-access").unwrap();
    assert!(
        FileDoor {
            filesystem: &unrestricted
        }
        .resolve("../outside.txt", true, None)
        .is_ok()
    );
}

#[cfg(unix)]
#[test]
fn symlink_then_parent_cannot_escape_the_file_door() {
    use std::os::unix::fs::symlink;
    let temp = Temp::new();
    let workspace = temp.0.join("workspace");
    let outside = temp.0.join("other/nested");
    std::fs::create_dir_all(&workspace).unwrap();
    std::fs::create_dir_all(&outside).unwrap();
    symlink(&outside, workspace.join("link")).unwrap();
    let view = FilesystemView::local(&workspace, "workspace-write").unwrap();
    let door = FileDoor { filesystem: &view };
    assert!(door.resolve("link/../secret", true, None).is_err());
}

#[test]
fn only_named_secrets_are_copied_and_resolvable() {
    let temp = Temp::new();
    let source = temp.0.join("source.env");
    let destination = temp.0.join("secret.env");
    std::fs::write(&source, "A_KEY=alpha\nB_KEY=beta\n").unwrap();
    copy_named_secrets(&source, &["A_KEY".into()], &destination).unwrap();
    assert_eq!(
        std::fs::read_to_string(&destination).unwrap(),
        "A_KEY=alpha\n"
    );
    let door = IdentityDoor {
        pid: 7,
        capability_id: "tool".into(),
        access_mode: "workspace-write".into(),
        secret_file: destination.to_string_lossy().into(),
        secret_names: vec!["A_KEY".into()],
    };
    assert_eq!(door.resolve_secret("A_KEY").unwrap(), "alpha");
    assert!(door.resolve_secret("B_KEY").is_err());
    assert!(
        copy_named_secrets(&source, &["MISSING".into()], &temp.0.join("never-created")).is_err()
    );
    assert!(!temp.0.join("never-created").exists());
}

#[test]
fn host_limits_and_supervisor_deadlines_remain_separate_from_virtual_pages() {
    assert!(lifecycle::sample_memory_bytes().is_some_and(|bytes| bytes > 0));
    let policy = HostExecutionPolicy {
        max_runtime_seconds: Some(2.),
        max_memory_bytes: Some(100),
        heartbeat_interval_seconds: Some(1.),
        heartbeat_timeout_seconds: 2.,
        ..Default::default()
    };
    assert!(!lifecycle::deadline_reached(&policy, 1.9));
    assert!(lifecycle::deadline_reached(&policy, 2.));
    assert!(!lifecycle::memory_over_limit(&policy, Some(100)));
    assert!(lifecycle::memory_over_limit(&policy, Some(101)));
    assert!(lifecycle::heartbeat_late(&policy, Some(0.), 3.));
    assert!(!lifecycle::heartbeat_late(&policy, Some(2.), 3.));
    assert_eq!(
        host_adapter::host_limit_request(&policy)["enforced_by"],
        "host"
    );
    assert_eq!(
        host_adapter::apply_host_limits(0, &policy)["applied"],
        false
    );
    assert!(
        HostExecutionPolicy {
            max_runtime_seconds: Some(f64::NAN),
            ..Default::default()
        }
        .validate()
        .is_err()
    );
}
