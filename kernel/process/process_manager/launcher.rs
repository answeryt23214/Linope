//! Manifest launch. The command array is not joined into a shell line.
use crate::{KernelError, Result};
use std::{
    path::{Path, PathBuf},
    process::{Child, Command},
};

pub struct Spawned {
    pub child: Child,
    pub os_identity: String,
    pub stderr: Option<std::process::ChildStderr>,
}

pub fn resolve_program(program: &str, manifest_dir: &Path) -> Result<PathBuf> {
    let path = Path::new(program);
    if path.is_absolute() {
        return Ok(path.to_path_buf());
    }
    if program.contains('/') || program.contains('\\') {
        return Ok(manifest_dir.join(path));
    }
    let path_var = std::env::var_os("PATH").unwrap_or_default();
    for directory in std::env::split_paths(&path_var) {
        let candidate = directory.join(program);
        if candidate.is_file() {
            return Ok(candidate);
        }
        #[cfg(windows)]
        {
            for suffix in [".exe", ".cmd", ".bat"] {
                let suffixed = directory.join(format!("{program}{suffix}"));
                if suffixed.is_file() {
                    return Ok(suffixed);
                }
            }
        }
    }
    Err(KernelError::new(
        "LookupError",
        format!("Program was not found: {program}"),
    ))
}

fn ensure_executable(path: &Path) -> Result<()> {
    if !path.is_file() {
        return Err(KernelError::new(
            "LookupError",
            format!("Program was not found: {}", path.display()),
        ));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = std::fs::metadata(path)?.permissions().mode();
        if mode & 0o111 == 0 {
            return Err(KernelError::permission(format!(
                "Program is not executable: {}",
                path.display()
            )));
        }
    }
    Ok(())
}

pub fn spawn(manifest_dir: &Path, command: &[String], bootstrap: &str) -> Result<Spawned> {
    if command.is_empty() {
        return Err(KernelError::value("The launch command is empty"));
    }
    ensure_executable(Path::new(&command[0]))?;
    let mut child = Command::new(&command[0]);
    child
        .args(&command[1..])
        .current_dir(manifest_dir)
        .env_clear()
        .envs(std::env::vars_os().filter(|(key, _)| {
            matches!(
                key.to_string_lossy().to_ascii_uppercase().as_str(),
                "PATH"
                    | "SYSTEMROOT"
                    | "WINDIR"
                    | "TEMP"
                    | "TMP"
                    | "HOME"
                    | "USERPROFILE"
                    | "LANG"
                    | "PATHEXT"
            )
        }))
        .env_remove("LINOPE_ADMIN_TOKEN")
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::piped());
    crate::environment::compute::hide_window(&mut child);
    match child.spawn() {
        Ok(mut child) => {
            use std::io::Write;
            if let Err(e) = child.stdin.take().unwrap().write_all(bootstrap.as_bytes()) {
                let _ = child.kill();
                let _ = child.wait();
                return Err(e.into());
            }
            let os_pid = i64::from(child.id());
            Ok(Spawned {
                os_identity: super::liveness::process_identity(os_pid),
                stderr: child.stderr.take(),
                child,
            })
        }
        Err(error) => Err(KernelError::runtime(error.to_string())),
    }
}
