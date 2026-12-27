use super::filesystem::FilesystemView;
use super::mount::{canonical, inside};
use crate::{KernelError, Result};
use std::path::{Component, Path, PathBuf};
pub struct FileDoor<'a> {
    pub filesystem: &'a FilesystemView,
}
impl FileDoor<'_> {
    pub fn resolve(&self, path: &str, write: bool, base: Option<&Path>) -> Result<PathBuf> {
        let base = base
            .map(Path::to_path_buf)
            .unwrap_or(self.filesystem.root_path("workspace")?);
        self.filesystem
            .locate(&super::mount::from_base(&base, Path::new(path))?, write)
    }
    pub fn read_text(&self, path: &str, base: Option<&Path>) -> Result<String> {
        Ok(std::fs::read_to_string(self.resolve(path, false, base)?)?)
    }
    pub fn write_text(&self, path: &str, text: &str, base: Option<&Path>) -> Result<PathBuf> {
        let path = self.resolve(path, true, base)?;
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        std::fs::write(&path, text)?;
        Ok(path)
    }
    pub fn read_managed(
        &self,
        path: &str,
        base: Option<&Path>,
        workspace: &Path,
    ) -> Result<String> {
        let file = self.open_managed(path, false, base, workspace)?;
        let mut file = std::fs::File::open(file)?;
        let mut text = String::new();
        std::io::Read::read_to_string(&mut file, &mut text)?;
        Ok(text)
    }
    /// Administrative import: the capability receives text, never a filesystem handle.
    pub(crate) fn read_prompt(
        &self,
        raw: &str,
        workspace: &Path,
        roots: &[PathBuf],
        credentials: &[PathBuf],
    ) -> Result<(PathBuf, String)> {
        let denied = || KernelError::permission("Not an authorized prompt file");
        let candidate = workspace.join(raw);
        if !inside(workspace, &candidate)
            || candidate.components().any(|part| {
                let Component::Normal(name) = part else {
                    return false;
                };
                let name = name.to_string_lossy().to_lowercase();
                name.contains(':')
                    || name.ends_with(['.', ' '])
                    || name.eq_ignore_ascii_case(".linope")
            })
        {
            return Err(denied());
        }
        let path = self.open_managed(raw, false, Some(workspace), workspace)?;
        if !inside(workspace, &path)
            || !roots.iter().any(|root| inside(root, &path))
            || !path.extension().is_some_and(|ext| {
                ["md", "txt", "json"]
                    .iter()
                    .any(|s| ext.eq_ignore_ascii_case(s))
            })
            || credentials.iter().any(|item| inside(item, &path))
            || !path.is_file()
        {
            return Err(denied());
        }
        let mut file = std::fs::File::open(&path)?;
        if !single_regular_file(&file, &path)?
            || self.open_managed(raw, false, Some(workspace), workspace)? != path
        {
            return Err(denied());
        }
        let mut text = String::new();
        std::io::Read::read_to_string(&mut file, &mut text)?;
        Ok((path, text))
    }

    pub fn write_managed(
        &self,
        path: &str,
        text: &str,
        base: Option<&Path>,
        workspace: &Path,
    ) -> Result<PathBuf> {
        let path = self.open_managed(path, true, base, workspace)?;
        if let Some(parent) = path.parent() {
            std::fs::create_dir_all(parent)?;
        }
        let mut file = std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .truncate(true)
            .open(&path)?;
        std::io::Write::write_all(&mut file, text.as_bytes())?;
        Ok(path)
    }
    pub fn list_managed(
        &self,
        path: &str,
        base: Option<&Path>,
        workspace: &Path,
    ) -> Result<Vec<String>> {
        let path = self.open_managed(path, false, base, workspace)?;
        let mut names = Vec::new();
        for entry in std::fs::read_dir(&path)? {
            let name = entry?.file_name().to_string_lossy().into_owned();
            if self
                .open_managed(
                    path.join(&name).to_string_lossy().as_ref(),
                    false,
                    None,
                    workspace,
                )
                .is_ok()
            {
                names.push(name);
            }
        }
        names.sort();
        Ok(names)
    }
    pub fn stat_managed(
        &self,
        path: &str,
        base: Option<&Path>,
        workspace: &Path,
    ) -> Result<serde_json::Value> {
        let path = self.open_managed(path, false, base, workspace)?;
        let meta = std::fs::metadata(&path)?;
        Ok(serde_json::json!({
            "path": path,
            "is_dir": meta.is_dir(),
            "mtime_ms": meta.modified().ok().and_then(|t|t.duration_since(std::time::UNIX_EPOCH).ok()).map(|d|d.as_millis()),
            "len": meta.len(),
        }))
    }
    pub fn mkdir_managed(
        &self,
        path: &str,
        base: Option<&Path>,
        workspace: &Path,
    ) -> Result<PathBuf> {
        let path = self.open_managed(path, true, base, workspace)?;
        std::fs::create_dir_all(&path)?;
        Ok(path)
    }
    pub fn open_managed(
        &self,
        path: &str,
        write: bool,
        base: Option<&Path>,
        workspace: &Path,
    ) -> Result<PathBuf> {
        let base = base
            .map(Path::to_path_buf)
            .unwrap_or(self.filesystem.root_path("workspace")?);
        let raw = if Path::new(path).is_absolute() {
            PathBuf::from(path)
        } else {
            base.join(path)
        };
        let lexical = walk_without_reparse(&raw)?;
        if is_kernel_control(&lexical, workspace) {
            return Err(KernelError::permission(
                "Kernel control data is not available through a workspace file grant",
            ));
        }
        let resolved = self.filesystem.locate(&lexical, write)?;
        if is_kernel_control(&resolved, workspace) {
            return Err(KernelError::permission(
                "Kernel control data is not available through a workspace file grant",
            ));
        }
        let again = canonical(&resolved)?;
        if again != resolved && !inside(&resolved, &again) {
            return Err(KernelError::permission(
                "The file changed between the authorization check and the open",
            ));
        }
        Ok(again)
    }
}

pub fn is_kernel_control(path: &Path, workspace: &Path) -> bool {
    let control = workspace.join(".linope");
    inside(&control, path)
        || path
            .components()
            .any(|component| component.as_os_str().eq_ignore_ascii_case(".linope"))
}

fn walk_without_reparse(path: &Path) -> Result<PathBuf> {
    let mut current = PathBuf::new();
    for component in path.components() {
        match component {
            Component::Prefix(_) | Component::RootDir => current.push(component.as_os_str()),
            Component::CurDir => {}
            Component::ParentDir => {
                return Err(KernelError::permission(
                    "The path leaves the authorized root",
                ));
            }
            Component::Normal(part) => {
                current.push(part);
                if let Ok(meta) = std::fs::symlink_metadata(&current)
                    && is_reparse(&meta)
                {
                    return Err(KernelError::permission(
                        "A symlink or reparse point is not an authorized file target",
                    ));
                }
            }
        }
    }
    Ok(current)
}

fn is_reparse(meta: &std::fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if meta.file_attributes() & 0x400 != 0 {
            return true;
        }
    }
    meta.file_type().is_symlink()
}

// A second hard link could be a credential or a file outside the grant.
fn single_regular_file(file: &std::fs::File, path: &Path) -> Result<bool> {
    let metadata = file.metadata()?;
    if !metadata.is_file() || is_reparse(&metadata) {
        return Ok(false);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let actual = std::fs::symlink_metadata(path)?;
        Ok(metadata.nlink() == 1
            && metadata.dev() == actual.dev()
            && metadata.ino() == actual.ino())
    }
    #[cfg(windows)]
    {
        use std::{
            ffi::c_void,
            os::windows::{ffi::OsStringExt, io::AsRawHandle},
        };
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn GetFileInformationByHandle(file: *mut c_void, info: *mut u32) -> i32;
            fn GetFinalPathNameByHandleW(
                file: *mut c_void,
                buffer: *mut u16,
                len: u32,
                flags: u32,
            ) -> u32;
        }
        // BY_HANDLE_FILE_INFORMATION is 13 DWORDs. nNumberOfLinks is DWORD 10 (zero-based).
        let mut info = [0u32; 13];
        let mut buffer = vec![0u16; 32768];
        // SAFETY: the file owns a live handle, both output buffers have the documented capacity.
        let length = unsafe {
            if GetFileInformationByHandle(file.as_raw_handle(), info.as_mut_ptr()) == 0
                || info[10] != 1
            {
                return Ok(false);
            }
            GetFinalPathNameByHandleW(
                file.as_raw_handle(),
                buffer.as_mut_ptr(),
                buffer.len() as u32,
                0,
            ) as usize
        };
        if length == 0 || length >= buffer.len() {
            return Ok(false);
        }
        let actual = super::mount::clean_prefix(PathBuf::from(std::ffi::OsString::from_wide(
            &buffer[..length],
        )));
        Ok(actual == path)
    }
    #[cfg(not(any(windows, unix)))]
    {
        let _ = path;
        Ok(false)
    }
}

pub fn create_file(
    cwd: &Path,
    relative: &str,
    assignment: Option<(&str, &str)>,
) -> Result<serde_json::Value> {
    let path = super::mount::from_base(cwd, Path::new(relative))?;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    if let Some((key, value)) = assignment {
        let text = if path.is_file() {
            std::fs::read_to_string(&path)?
        } else {
            String::new()
        };
        let mut replaced = false;
        let mut lines = Vec::new();
        for line in text.lines() {
            if line
                .split_once('=')
                .is_some_and(|(name, _)| name.trim() == key)
            {
                lines.push(format!("{key}={value}"));
                replaced = true;
            } else {
                lines.push(line.into());
            }
        }
        if !replaced {
            lines.push(format!("{key}={value}"));
        }
        std::fs::write(&path, lines.join("\n") + "\n")?;
    } else if !path.exists() {
        std::fs::write(&path, "")?;
    }
    Ok(serde_json::json!({"path": path}))
}

pub fn read_credentials(path: &Path) -> Result<std::collections::BTreeMap<String, String>> {
    let mut values = std::collections::BTreeMap::new();
    for raw in std::fs::read_to_string(path)?
        .trim_start_matches('\u{feff}')
        .lines()
    {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let (key, value) = line
            .strip_prefix("export ")
            .unwrap_or(line)
            .split_once('=')
            .ok_or_else(|| KernelError::new("UsageError", "Invalid environment assignment"))?;
        let key = key.trim();
        if key.is_empty() || !key.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
            return Err(KernelError::new("UsageError", "Invalid environment name"));
        }
        let mut value = value.trim();
        for quote in ['\'', '"'] {
            if let Some(quoted) = value
                .strip_prefix(quote)
                .and_then(|v| v.strip_suffix(quote))
            {
                value = quoted;
                break;
            }
        }
        values.insert(key.into(), value.into());
    }
    Ok(values)
}
