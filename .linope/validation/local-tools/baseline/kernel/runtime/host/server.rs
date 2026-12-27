//! Resident workspace kernel. One file-mailbox loop for every session.

use crate::runtime::KernelRuntime;
use crate::{KernelError, Result};
use std::{
    path::PathBuf,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::Duration,
};

pub fn serve(workspace: PathBuf, install: PathBuf) -> Result<()> {
    let mut kernel = KernelRuntime::open(workspace, install)?;
    let interrupted = Arc::new(AtomicBool::new(false));
    let flag = interrupted.clone();
    ctrlc::set_handler(move || flag.store(true, Ordering::Relaxed))
        .map_err(|error| KernelError::runtime(error.to_string()))?;
    let mut wait = 20u64;
    loop {
        let active = kernel.pump()?;
        if kernel.stopping() || interrupted.load(Ordering::Relaxed) {
            return Ok(());
        }
        if active {
            wait = 20;
        } else {
            wait = (wait + 5).min(60);
        }
        std::thread::sleep(Duration::from_millis(wait));
    }
}
