use crate::{
    Result,
    process::resource_record::{ProcessResourceBook, RecordStatus},
};
pub fn process_matches(pid: i64, identity: &str) -> bool {
    let (alive, current) = inspect(pid);
    alive && (identity.is_empty() || current.is_empty() || identity == current)
}
pub fn process_identity(pid: i64) -> String {
    let (alive, id) = inspect(pid);
    if alive { id } else { String::new() }
}
pub fn reap_dead(book: &mut ProcessResourceBook) -> Result<()> {
    let dead: Vec<_> = book
        .records
        .values()
        // An epoch-bound record uses a logical PID. Only the runtime's Child
        // handle can determine when that host process has exited.
        .filter(|r| {
            r.kernel_epoch.is_empty()
                && r.status == RecordStatus::Ready
                && !process_matches(r.pid, &r.started)
        })
        .map(|r| r.pid)
        .collect();
    for pid in dead {
        book.close(pid)?;
    }
    Ok(())
}
#[cfg(windows)]
fn inspect(pid: i64) -> (bool, String) {
    use std::ffi::c_void;
    #[repr(C)]
    #[derive(Default)]
    struct FileTime {
        lo: u32,
        hi: u32,
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> *mut c_void;
        fn CloseHandle(handle: *mut c_void) -> i32;
        fn GetExitCodeProcess(handle: *mut c_void, code: *mut u32) -> i32;
        fn GetProcessTimes(
            handle: *mut c_void,
            created: *mut FileTime,
            exit: *mut FileTime,
            kernel: *mut FileTime,
            user: *mut FileTime,
        ) -> i32;
    }
    if pid <= 0 || pid > u32::MAX as i64 {
        return (false, String::new());
    }
    unsafe {
        let handle = OpenProcess(0x1000, 0, pid as u32);
        if handle.is_null() {
            return (false, String::new());
        }
        let mut code = 0;
        let alive = GetExitCodeProcess(handle, &mut code) != 0 && code == 259;
        let (mut created, mut exit, mut kernel, mut user) = (
            FileTime::default(),
            FileTime::default(),
            FileTime::default(),
            FileTime::default(),
        );
        let id = if alive
            && GetProcessTimes(handle, &mut created, &mut exit, &mut kernel, &mut user) != 0
        {
            format!("win:{}", ((created.hi as u64) << 32) | created.lo as u64)
        } else {
            String::new()
        };
        CloseHandle(handle);
        (alive, id)
    }
}
#[cfg(unix)]
fn inspect(pid: i64) -> (bool, String) {
    if pid <= 0 || pid > i32::MAX as i64 {
        return (false, String::new());
    }
    if unsafe { libc::kill(pid as libc::pid_t, 0) } != 0
        && std::io::Error::last_os_error().raw_os_error() != Some(libc::EPERM)
    {
        return (false, String::new());
    }
    let id = std::fs::read_to_string(format!("/proc/{pid}/stat"))
        .ok()
        .and_then(|text| {
            let (_, rest) = text.rsplit_once(')')?;
            rest.split_whitespace()
                .nth(19)
                .map(|start| format!("unix:{start}"))
        })
        .unwrap_or_default();
    #[cfg(target_os = "macos")]
    let id = {
        std::process::Command::new("ps")
            .args(["-o", "lstart=", "-p", &pid.to_string()])
            .output()
            .ok()
            .filter(|output| output.status.success())
            .map(|output| format!("darwin:{}", String::from_utf8_lossy(&output.stdout).trim()))
            .unwrap_or(id)
    };
    (true, id)
}
