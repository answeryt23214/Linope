use super::policy::HostExecutionPolicy;
pub fn deadline_reached(policy: &HostExecutionPolicy, elapsed: f64) -> bool {
    policy
        .max_runtime_seconds
        .is_some_and(|limit| elapsed >= limit)
}
pub fn memory_over_limit(policy: &HostExecutionPolicy, used: Option<u64>) -> bool {
    policy
        .max_memory_bytes
        .zip(used)
        .is_some_and(|(limit, used)| used > limit)
}
pub fn heartbeat_late(policy: &HostExecutionPolicy, last: Option<f64>, now: f64) -> bool {
    policy.heartbeat_interval_seconds.is_some()
        && last.is_none_or(|last| now - last > policy.heartbeat_timeout_seconds)
}

pub fn ask_stop(policy: &HostExecutionPolicy, elapsed: f64, mut stop: impl FnMut()) -> bool {
    if !deadline_reached(policy, elapsed) {
        return false;
    }
    stop();
    true
}

/// Best-effort host working-set sample. It never changes a virtual memory page.
pub fn sample_memory_bytes() -> Option<u64> {
    #[cfg(unix)]
    {
        let mut usage = std::mem::MaybeUninit::<libc::rusage>::uninit();
        if unsafe { libc::getrusage(libc::RUSAGE_SELF, usage.as_mut_ptr()) } != 0 {
            return None;
        }
        let bytes = unsafe { usage.assume_init().ru_maxrss } as u64;
        Some(if cfg!(target_os = "macos") {
            bytes
        } else {
            bytes * 1024
        })
    }
    #[cfg(windows)]
    {
        use std::ffi::c_void;
        #[repr(C)]
        struct Counters {
            cb: u32,
            faults: u32,
            peak_working: usize,
            working: usize,
            peak_pool: usize,
            pool: usize,
            peak_nonpaged: usize,
            nonpaged: usize,
            pagefile: usize,
            peak_pagefile: usize,
        }
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn GetCurrentProcess() -> *mut c_void;
        }
        #[link(name = "psapi")]
        unsafe extern "system" {
            fn GetProcessMemoryInfo(handle: *mut c_void, counters: *mut Counters, size: u32)
            -> i32;
        }
        let mut counters: Counters = unsafe { std::mem::zeroed() };
        counters.cb = std::mem::size_of::<Counters>() as u32;
        if unsafe {
            GetProcessMemoryInfo(
                GetCurrentProcess(),
                &mut counters,
                std::mem::size_of::<Counters>() as u32,
            )
        } == 0
        {
            None
        } else {
            Some(counters.working as u64)
        }
    }
}
