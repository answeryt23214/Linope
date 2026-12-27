use super::policy::HostExecutionPolicy;
use serde_json::{Value, json};
pub fn host_limit_request(policy: &HostExecutionPolicy) -> Value {
    json!({"enforced_by":"host","max_memory_bytes":policy.max_memory_bytes,"max_runtime_seconds":policy.max_runtime_seconds})
}
pub fn apply_host_limits(pid: i64, policy: &HostExecutionPolicy) -> Value {
    let mut request = host_limit_request(policy);
    request["applied"] = json!(false);
    if policy.max_memory_bytes.is_none() && policy.max_runtime_seconds.is_none() {
        return request;
    }
    if pid <= 0 {
        request["reason"] = json!("no process");
        return request;
    }
    #[cfg(target_os = "linux")]
    {
        if let Some(bytes) = policy.max_memory_bytes {
            let limit = libc::rlimit {
                rlim_cur: bytes,
                rlim_max: bytes,
            };
            // A best-effort limit on the existing child, matching the old host adapter.
            let applied = unsafe {
                libc::prlimit(
                    pid as libc::pid_t,
                    libc::RLIMIT_AS,
                    &limit,
                    std::ptr::null_mut(),
                ) == 0
            };
            request["applied"] = json!(applied);
        }
    }
    if request["applied"] != true {
        request["reason"] = json!(if cfg!(windows) {
            "windows job is left to the host supervisor"
        } else {
            "host did not apply a memory limit"
        });
    }
    request
}
