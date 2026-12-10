use super::filesystem::FilesystemView;
use crate::Result;
use std::path::{Path, PathBuf};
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
}
