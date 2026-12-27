//! Drain plugin stderr from launch until the pipe closes.
use std::io::Read;
use std::process::ChildStderr;
use std::sync::mpsc::{self, Receiver};
use std::thread;

pub struct PluginCapture {
    pub rx: Receiver<Vec<u8>>,
}

pub fn start(mut stderr: ChildStderr) -> PluginCapture {
    let (tx, rx) = mpsc::channel();
    thread::Builder::new()
        .name("linope-plugin-stderr".into())
        .spawn(move || {
            let mut buf = [0u8; 1024];
            loop {
                match stderr.read(&mut buf) {
                    Ok(0) => break,
                    Ok(n) => {
                        if tx.send(buf[..n].to_vec()).is_err() {
                            break;
                        }
                    }
                    Err(_) => break,
                }
            }
        })
        .ok();
    PluginCapture { rx }
}
