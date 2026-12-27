//! LP package discovery. Scanning reads descriptors and never executes plugin code.
use crate::{KernelError, Result};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::{Path, PathBuf},
};

const MAGIC: &[u8; 4] = b"LP01";
const FORMAT_VERSION: u16 = 1;
const HEADER_LEN: usize = 32;
const DIR_ENTRY_LEN: usize = 24;
const REQUIRED: u16 = 1;
const SECTION_DESCRIPTOR: u16 = 1;
const SECTION_PROGRAM: u16 = 2;
const SECTION_PROMPTS: u16 = 3;
const SECTION_RESOURCES: u16 = 4;
const SECTION_PRIVATE: u16 = 5;
const KNOWN_SECTIONS: &[u16] = &[
    SECTION_DESCRIPTOR,
    SECTION_PROGRAM,
    SECTION_PROMPTS,
    SECTION_RESOURCES,
    SECTION_PRIVATE,
];

#[derive(Clone, Debug)]
pub struct PluginPackage {
    pub path: PathBuf,
    pub hash: String,
    pub descriptor: Value,
    pub private: Value,
    pub unavailable: Option<String>,
}

#[derive(Clone, Debug, Default)]
pub struct PluginIndex {
    packages: BTreeMap<String, PluginPackage>,
    aliases: BTreeMap<String, String>,
}

impl PluginIndex {
    pub fn scan(install: &Path) -> Result<Self> {
        let mut index = Self::default();
        for path in discover_files(install)? {
            match read_package(&path) {
                Ok(package) => index.insert(package)?,
                Err(error) => {
                    return Err(KernelError::value(format!("{}: {error}", path.display())));
                }
            }
        }
        Ok(index)
    }

    fn insert(&mut self, package: PluginPackage) -> Result<()> {
        let id = package
            .descriptor
            .get("id")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        if id.is_empty() {
            return Err(KernelError::value(format!(
                "{}: plugin id is missing",
                package.path.display()
            )));
        }
        validate_identity(&package)?;
        if is_library(&package.descriptor) {
            return Ok(());
        }
        if self.packages.contains_key(&id) || self.aliases.contains_key(&id) {
            return Err(KernelError::value(format!(
                "{}: duplicate plugin id {id}",
                package.path.display()
            )));
        }
        for alias in aliases(&package.descriptor) {
            if alias == id {
                continue;
            }
            if self.packages.contains_key(&alias) || self.aliases.contains_key(&alias) {
                return Err(KernelError::value(format!(
                    "{}: duplicate plugin alias {alias}",
                    package.path.display()
                )));
            }
            self.aliases.insert(alias, id.clone());
        }
        self.packages.insert(id, package);
        Ok(())
    }

    pub fn get(&self, name: &str) -> Result<&PluginPackage> {
        let id = self.aliases.get(name).map(String::as_str).unwrap_or(name);
        self.packages
            .get(id)
            .ok_or_else(|| KernelError::new("LookupError", format!("Unknown capability: {name}")))
    }

    pub fn canonical_id<'a>(&'a self, name: &'a str) -> Result<&'a str> {
        if self.packages.contains_key(name) {
            return Ok(name);
        }
        self.aliases
            .get(name)
            .map(String::as_str)
            .ok_or_else(|| KernelError::new("LookupError", format!("Unknown capability: {name}")))
    }

    pub fn packages(&self) -> impl Iterator<Item = &PluginPackage> {
        self.packages.values()
    }

    pub fn catalog_ids(&self) -> Vec<String> {
        let mut ids: BTreeSet<String> = self.packages.keys().cloned().collect();
        ids.extend(self.aliases.keys().cloned());
        ids.into_iter().collect()
    }
}

impl PluginPackage {
    pub fn id(&self) -> &str {
        self.descriptor["id"].as_str().unwrap_or("")
    }

    pub fn purpose(&self) -> &str {
        self.descriptor["purpose"].as_str().unwrap_or(self.id())
    }

    pub fn spec_for(&self, requested: &str) -> Value {
        let mut spec = self.descriptor.clone();
        spec["id"] = json!(requested);
        spec
    }

    pub fn prompt(&self, name: &str) -> Result<Option<String>> {
        let bytes = fs::read(&self.path)
            .map_err(|error| KernelError::value(format!("{}: {error}", self.path.display())))?;
        if hex_digest(&bytes) != self.hash {
            return Err(KernelError::permission("LP changed after discovery"));
        }
        let parsed = parse_lp(&bytes, &self.path)?;

        Ok(parsed
            .prompts
            .get(name)
            .map(|data| String::from_utf8_lossy(data).into_owned()))
    }

    pub fn system_prompt(&self) -> Result<String> {
        let names = self.descriptor["system_prompts"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        let mut parts = Vec::new();
        for name in names {
            let Some(name) = name.as_str() else { continue };
            if let Some(text) = self.prompt(name)? {
                parts.push(text);
            }
        }
        Ok(parts.join("\n\n"))
    }

    pub fn tool_prompt(&self) -> Result<Option<String>> {
        self.prompt("tool.md")
    }

    pub fn extract(&self, install: &Path) -> Result<PathBuf> {
        if let Some(reason) = &self.unavailable {
            return Err(KernelError::value(reason.clone()));
        }
        let cache = install.join(".lp-cache").join(format!(
            "{}-{}",
            self.id().replace('/', "_"),
            &self.hash[..16]
        ));
        let marker = cache.join(".lp-ready");
        let bytes = fs::read(&self.path)
            .map_err(|error| KernelError::value(format!("{}: {error}", self.path.display())))?;
        if hex_digest(&bytes) != self.hash {
            return Err(KernelError::permission("LP changed after discovery"));
        }
        let parsed = parse_lp(&bytes, &self.path)?;
        if marker.is_file() {
            if fs::read(&marker)? != self.hash.as_bytes() {
                return Err(KernelError::permission("Invalid package cache marker"));
            }
            for (name, data) in &parsed.program {
                let target = safe_join(&cache, name)?;
                if fs::read(target)? != *data {
                    return Err(KernelError::permission("Modified plugin cache"));
                }
            }
            return Ok(cache);
        }
        if cache.exists() {
            let _ = fs::remove_dir_all(&cache);
        }
        fs::create_dir_all(&cache)?;
        for (name, data) in parsed.program {
            let target = safe_join(&cache, &name)?;
            if let Some(parent) = target.parent() {
                fs::create_dir_all(parent)?;
            }
            fs::write(&target, data)?;
        }
        fs::write(
            cache.join("descriptor.json"),
            serde_json::to_vec_pretty(&self.descriptor)?,
        )?;
        fs::write(marker, self.hash.as_bytes())?;
        Ok(cache)
    }

    pub fn command(&self, cache: &Path) -> Result<Vec<String>> {
        let entry = self.descriptor["entry"]["command"]
            .as_array()
            .ok_or_else(|| {
                KernelError::value(format!("{}: entry command is missing", self.path.display()))
            })?;
        let mut command = Vec::new();
        for (index, item) in entry.iter().enumerate() {
            command.push(resolve_entry_item(item, index, cache, &self.path)?);
        }
        if command.is_empty() {
            return Err(KernelError::value("The launch command is empty"));
        }
        Ok(command)
    }
}

struct ParsedLp {
    descriptor: Value,
    program: BTreeMap<String, Vec<u8>>,
    prompts: BTreeMap<String, Vec<u8>>,
    private: Value,
    saw_private: bool,
}

fn discover_files(install: &Path) -> Result<Vec<PathBuf>> {
    let mut files = Vec::new();
    collect_lp(install, &mut files)?;
    collect_lp(&install.join("plugins"), &mut files)?;
    files.sort();
    files.dedup();
    Ok(files)
}

fn collect_lp(directory: &Path, files: &mut Vec<PathBuf>) -> Result<()> {
    let entries = match fs::read_dir(directory) {
        Ok(entries) => entries,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(error) => return Err(error.into()),
    };
    for entry in entries {
        let path = entry?.path();
        if path.is_file() && path.extension().and_then(|ext| ext.to_str()) == Some("lp") {
            files.push(path);
        }
    }
    Ok(())
}

fn read_package(path: &Path) -> Result<PluginPackage> {
    let bytes = fs::read(path)?;
    let parsed = parse_lp(&bytes, path)?;
    let mut descriptor = parsed.descriptor;
    if descriptor
        .get("platform")
        .and_then(Value::as_str)
        .is_some_and(|platform| platform != current_platform())
    {
        return Err(KernelError::value(format!(
            "platform mismatch: package is {}, host is {}",
            descriptor["platform"].as_str().unwrap_or(""),
            current_platform()
        )));
    }
    let mut private = parsed.private;
    if let Some(duplicated) = descriptor.get("private").cloned() {
        if parsed.saw_private && duplicated != private {
            return Err(KernelError::value(format!(
                "{}: descriptor private config differs from the private section",
                path.display()
            )));
        }
        if !parsed.saw_private {
            private = duplicated;
        }
    }
    if let Some(object) = descriptor.as_object_mut() {
        object.remove("private");
    }
    let unavailable = runtime_unavailable(&descriptor);
    if descriptor.get("unavailable").is_none()
        && let Some(reason) = &unavailable
    {
        descriptor["unavailable"] = json!(reason);
    }
    Ok(PluginPackage {
        path: path.to_path_buf(),
        hash: hex_digest(&bytes),
        descriptor,
        private,
        unavailable,
    })
}

fn parse_lp(bytes: &[u8], path: &Path) -> Result<ParsedLp> {
    if bytes.len() < HEADER_LEN {
        return Err(KernelError::value("LP header is truncated"));
    }
    if &bytes[..4] != MAGIC {
        return Err(KernelError::value("LP identifier is missing"));
    }
    let version = u16_at(bytes, 4)?;
    if version != FORMAT_VERSION {
        return Err(KernelError::value(format!(
            "Unsupported LP format version: {version}"
        )));
    }
    let count = u32_at(bytes, 8)? as usize;
    let directory_offset = u64_at(bytes, 12)? as usize;
    let directory_length = u64_at(bytes, 20)? as usize;
    if directory_offset != HEADER_LEN {
        return Err(KernelError::value("LP directory offset is invalid"));
    }
    if directory_length != count.saturating_mul(DIR_ENTRY_LEN) {
        return Err(KernelError::value("LP directory length is invalid"));
    }
    let directory_end = directory_offset
        .checked_add(directory_length)
        .ok_or_else(|| KernelError::value("LP directory overflows"))?;
    if directory_end > bytes.len() {
        return Err(KernelError::value("LP directory is truncated"));
    }

    let mut descriptor = None;
    let mut program = None;
    let mut prompts = BTreeMap::new();
    let mut private = json!({});
    let mut saw_private = false;
    let mut saw_required_descriptor = false;
    let mut saw_required_program = false;
    for index in 0..count {
        let base = directory_offset + index * DIR_ENTRY_LEN;
        let kind = u16_at(bytes, base)?;
        let flags = u16_at(bytes, base + 2)?;
        let offset = u64_at(bytes, base + 4)? as usize;
        let length = u64_at(bytes, base + 12)? as usize;
        let end = offset
            .checked_add(length)
            .ok_or_else(|| KernelError::value("LP section overflows"))?;
        if end > bytes.len() {
            return Err(KernelError::value(format!(
                "LP section {kind} exceeds the file boundary"
            )));
        }
        let data = &bytes[offset..end];
        let required = flags & REQUIRED != 0;
        if required && !KNOWN_SECTIONS.contains(&kind) {
            return Err(KernelError::value(format!(
                "Unsupported required LP section: {kind}"
            )));
        }
        match kind {
            SECTION_DESCRIPTOR => {
                saw_required_descriptor |= required;
                descriptor = Some(serde_json::from_slice(data).map_err(|error| {
                    KernelError::value(format!("LP descriptor is invalid: {error}"))
                })?);
            }
            SECTION_PROGRAM => {
                saw_required_program |= required;
                program = Some(decode_archive(data)?);
            }
            SECTION_PROMPTS => prompts = decode_archive(data)?,
            SECTION_RESOURCES => {}
            SECTION_PRIVATE => {
                saw_private = true;
                private = serde_json::from_slice(data).map_err(|error| {
                    KernelError::value(format!("LP private config is invalid: {error}"))
                })?;
            }
            _ => {}
        }
    }
    if !saw_required_descriptor || !saw_required_program {
        return Err(KernelError::value("LP is missing a required section"));
    }
    let descriptor = descriptor.ok_or_else(|| KernelError::value("LP descriptor is missing"))?;
    let program = program.ok_or_else(|| KernelError::value("LP program is missing"))?;
    let _ = path;
    Ok(ParsedLp {
        descriptor,
        program,
        prompts,
        private,
        saw_private,
    })
}

fn decode_archive(bytes: &[u8]) -> Result<BTreeMap<String, Vec<u8>>> {
    if bytes.len() < 4 {
        return Err(KernelError::value("Archive is truncated"));
    }
    let count = u32_at(bytes, 0)? as usize;
    let mut offset = 4;
    let mut files = BTreeMap::new();
    for _ in 0..count {
        if offset + 2 > bytes.len() {
            return Err(KernelError::value("Archive path is truncated"));
        }
        let path_len = u16_at(bytes, offset)? as usize;
        offset += 2;
        if offset + path_len + 8 > bytes.len() {
            return Err(KernelError::value("Archive entry is truncated"));
        }
        let name = std::str::from_utf8(&bytes[offset..offset + path_len])
            .map_err(|_| KernelError::value("Archive path is not UTF-8"))?
            .to_string();
        offset += path_len;
        check_package_path(&name)?;
        let data_len = u64_at(bytes, offset)? as usize;
        offset += 8;
        let end = offset
            .checked_add(data_len)
            .ok_or_else(|| KernelError::value("Archive payload overflows"))?;
        if end > bytes.len() {
            return Err(KernelError::value(format!(
                "Archive payload is truncated: {name}"
            )));
        }
        if files
            .insert(name.clone(), bytes[offset..end].to_vec())
            .is_some()
        {
            return Err(KernelError::value(format!(
                "Duplicate archive path: {name}"
            )));
        }
        offset = end;
    }
    if offset != bytes.len() {
        return Err(KernelError::value("Archive has trailing bytes"));
    }
    Ok(files)
}

fn validate_identity(package: &PluginPackage) -> Result<()> {
    let id = package.id();
    check_plugin_id(id)?;
    for alias in aliases(&package.descriptor) {
        check_plugin_id(&alias)?;
    }
    if package.descriptor.get("trusted").is_some() {
        return Err(KernelError::value(
            "A plugin cannot claim trusted policy identity",
        ));
    }
    Ok(())
}

fn aliases(descriptor: &Value) -> Vec<String> {
    descriptor["aliases"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .map(str::to_owned)
        .collect()
}

fn is_library(descriptor: &Value) -> bool {
    descriptor.get("library").and_then(Value::as_bool) == Some(true)
        || descriptor.get("process").and_then(Value::as_bool) == Some(false)
}

fn runtime_unavailable(descriptor: &Value) -> Option<String> {
    if let Some(shared) = descriptor["runtime"]["shared"].as_str()
        && find_program(shared).is_none()
    {
        return Some(format!("Shared runtime {shared} is unavailable"));
    }
    None
}

fn resolve_entry_item(item: &Value, index: usize, cache: &Path, package: &Path) -> Result<String> {
    if let Some(object) = item.as_object() {
        if let Some(path) = object.get("package").and_then(Value::as_str) {
            return Ok(safe_join(cache, path)?.to_string_lossy().into_owned());
        }
        if let Some(program) = object.get("program").and_then(Value::as_str) {
            return Ok(program.to_string());
        }
        if let Some(arg) = object.get("arg").and_then(Value::as_str) {
            return Ok(arg.to_string());
        }
        return Err(KernelError::value(format!(
            "{}: entry argument is invalid",
            package.display()
        )));
    }
    let value = item.as_str().ok_or_else(|| {
        KernelError::value(format!("{}: entry argument is invalid", package.display()))
    })?;
    if index == 0 || Path::new(value).is_absolute() {
        return Ok(value.to_string());
    }
    if value.contains('/') || value.contains('\\') {
        return Ok(safe_join(cache, value)?.to_string_lossy().into_owned());
    }
    Ok(value.to_string())
}

fn find_program(program: &str) -> Option<PathBuf> {
    crate::process::process_manager::launcher::resolve_program(program, Path::new(".")).ok()
}

fn current_platform() -> String {
    let os = match std::env::consts::OS {
        "windows" => "win32",
        other => other,
    };
    let arch = match std::env::consts::ARCH {
        "x86_64" => "x64",
        "aarch64" => "arm64",
        other => other,
    };
    format!("{os}-{arch}")
}

fn hex_digest(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn check_plugin_id(id: &str) -> Result<()> {
    if id.is_empty()
        || id.contains('/')
        || id.contains('\\')
        || id.contains('\0')
        || id == "."
        || id == ".."
    {
        return Err(KernelError::value(format!("Invalid plugin id: {id}")));
    }
    Ok(())
}

fn check_package_path(name: &str) -> Result<()> {
    if name.is_empty()
        || name.contains('\\')
        || name.starts_with('/')
        || name
            .split('/')
            .any(|part| part.is_empty() || part == "." || part == "..")
    {
        return Err(KernelError::value(format!("Unsafe package path: {name}")));
    }
    Ok(())
}

fn safe_join(root: &Path, name: &str) -> Result<PathBuf> {
    check_package_path(name)?;
    let path = root.join(name);
    if !crate::environment::mount::inside(root, &path) {
        return Err(KernelError::permission("Path escapes the package cache"));
    }
    Ok(path)
}

fn u16_at(bytes: &[u8], offset: usize) -> Result<u16> {
    bytes
        .get(offset..offset + 2)
        .and_then(|slice| slice.try_into().ok())
        .map(u16::from_le_bytes)
        .ok_or_else(|| KernelError::value("LP field is truncated"))
}
fn u32_at(bytes: &[u8], offset: usize) -> Result<u32> {
    bytes
        .get(offset..offset + 4)
        .and_then(|slice| slice.try_into().ok())
        .map(u32::from_le_bytes)
        .ok_or_else(|| KernelError::value("LP field is truncated"))
}
fn u64_at(bytes: &[u8], offset: usize) -> Result<u64> {
    bytes
        .get(offset..offset + 8)
        .and_then(|slice| slice.try_into().ok())
        .map(u64::from_le_bytes)
        .ok_or_else(|| KernelError::value("LP field is truncated"))
}

pub fn context_limit(card: &Value, model: &str) -> u64 {
    let rules = &card["context_limits"];
    let fallback = rules["fallback"].as_u64().unwrap_or(256000);
    let Some(models) = rules["models"].as_object() else {
        return fallback;
    };
    let mut keys: Vec<_> = models.keys().cloned().collect();
    keys.sort_by(|a, b| b.len().cmp(&a.len()).then(a.cmp(b)));
    let lowered = model.to_ascii_lowercase();
    keys.into_iter()
        .find(|key| lowered.contains(&key.to_ascii_lowercase()))
        .and_then(|key| models[&key].as_u64())
        .unwrap_or(fallback)
}

#[cfg(test)]
pub(super) mod tests {
    use super::*;
    use crate::test_support::Temp;

    pub(crate) fn sample_descriptor(id: &str) -> Value {
        json!({
            "id": id,
            "purpose": "sample",
            "platform": current_platform(),
            "runtime": {"shared": "node"},
            "entry": {"command": [{"program": "node"}, {"package": "entry.js"}]},
            "resources": []
        })
    }

    pub(crate) fn pack(descriptor: &Value, extra_required: Option<u16>) -> Vec<u8> {
        let descriptor_bytes = serde_json::to_vec(descriptor).unwrap();
        let program = encode_archive(&[("entry.js", b"export {}\n")]);
        let mut sections = vec![
            (SECTION_DESCRIPTOR, REQUIRED, descriptor_bytes),
            (SECTION_PROGRAM, REQUIRED, program),
        ];
        if let Some(kind) = extra_required {
            sections.push((kind, REQUIRED, b"{}".to_vec()));
        }
        encode_lp(&sections)
    }

    fn encode_archive(files: &[(&str, &[u8])]) -> Vec<u8> {
        let mut out = (files.len() as u32).to_le_bytes().to_vec();
        for (name, data) in files {
            out.extend((name.len() as u16).to_le_bytes());
            out.extend(name.as_bytes());
            out.extend((data.len() as u64).to_le_bytes());
            out.extend(*data);
        }
        out
    }

    fn encode_lp(sections: &[(u16, u16, Vec<u8>)]) -> Vec<u8> {
        let directory_offset = HEADER_LEN;
        let directory_length = sections.len() * DIR_ENTRY_LEN;
        let mut cursor = directory_offset + directory_length;
        let mut directory = Vec::new();
        let mut payloads: Vec<u8> = Vec::new();
        for (kind, flags, data) in sections {
            directory.extend(kind.to_le_bytes());
            directory.extend(flags.to_le_bytes());
            directory.extend((cursor as u64).to_le_bytes());
            directory.extend((data.len() as u64).to_le_bytes());
            directory.extend(0u32.to_le_bytes());
            payloads.extend(data);
            cursor += data.len();
        }
        let mut out = Vec::new();
        out.extend(MAGIC);
        out.extend(FORMAT_VERSION.to_le_bytes());
        out.extend(0u16.to_le_bytes());
        out.extend((sections.len() as u32).to_le_bytes());
        out.extend((directory_offset as u64).to_le_bytes());
        out.extend((directory_length as u64).to_le_bytes());
        out.extend(0u32.to_le_bytes());
        out.extend(directory);
        out.extend(payloads);
        out
    }

    #[test]
    fn scan_reads_descriptor_without_running_program() {
        let temp = Temp::new();
        fs::create_dir_all(temp.0.join("plugins")).unwrap();
        fs::write(
            temp.0.join("plugins/tools.read.lp"),
            pack(&sample_descriptor("tools.read"), None),
        )
        .unwrap();
        let index = PluginIndex::scan(&temp.0).unwrap();
        assert_eq!(index.get("tools.read").unwrap().id(), "tools.read");
        assert!(!temp.0.join(".lp-cache").exists());
    }

    #[test]
    fn rejects_truncated_and_escaped_packages() {
        let temp = Temp::new();
        fs::write(temp.0.join("broken.lp"), b"LP01").unwrap();
        let error = PluginIndex::scan(&temp.0).unwrap_err().to_string();
        assert!(error.contains("broken.lp"));

        let mut escaped = sample_descriptor("tools.escape");
        escaped["id"] = json!("tools.escape");
        let descriptor_bytes = serde_json::to_vec(&escaped).unwrap();
        let program = encode_archive(&[("../escape.js", b"nope")]);
        let packed = encode_lp(&[
            (SECTION_DESCRIPTOR, REQUIRED, descriptor_bytes),
            (SECTION_PROGRAM, REQUIRED, program),
        ]);
        let other = Temp::new();
        fs::write(other.0.join("escape.lp"), packed).unwrap();
        let error = PluginIndex::scan(&other.0).unwrap_err().to_string();
        assert!(error.contains("Unsafe package path") || error.contains("escape.lp"));
    }

    #[test]
    fn rejects_duplicate_ids_and_policy_impersonation() {
        let temp = Temp::new();
        fs::create_dir_all(temp.0.join("plugins")).unwrap();
        fs::write(
            temp.0.join("plugins/a.lp"),
            pack(&sample_descriptor("tools.read"), None),
        )
        .unwrap();
        fs::write(
            temp.0.join("plugins/b.lp"),
            pack(&sample_descriptor("tools.read"), None),
        )
        .unwrap();
        let error = PluginIndex::scan(&temp.0).unwrap_err().to_string();
        assert!(error.contains("duplicate plugin id"));

        let other = Temp::new();
        let mut fake = sample_descriptor("tools.fake");
        fake["trusted"] = json!("policy");
        fs::write(other.0.join("fake.lp"), pack(&fake, None)).unwrap();
        let error = PluginIndex::scan(&other.0).unwrap_err().to_string();
        assert!(error.contains("trusted policy"));
    }

    #[test]
    fn rejects_unknown_required_section_and_skips_optional() {
        let temp = Temp::new();
        fs::write(
            temp.0.join("future.lp"),
            pack(&sample_descriptor("tools.future"), Some(99)),
        )
        .unwrap();
        let error = PluginIndex::scan(&temp.0).unwrap_err().to_string();
        assert!(error.contains("Unsupported required LP section"));

        let other = Temp::new();
        let descriptor_bytes = serde_json::to_vec(&sample_descriptor("tools.optional")).unwrap();
        let program = encode_archive(&[("entry.js", b"export {}\n")]);
        let packed = encode_lp(&[
            (SECTION_DESCRIPTOR, REQUIRED, descriptor_bytes),
            (SECTION_PROGRAM, REQUIRED, program),
            (99, 0, b"later".to_vec()),
        ]);
        fs::write(other.0.join("optional.lp"), packed).unwrap();
        assert!(
            PluginIndex::scan(&other.0)
                .unwrap()
                .get("tools.optional")
                .is_ok()
        );
    }

    #[test]
    fn library_packages_are_not_registered_as_processes() {
        let temp = Temp::new();
        let mut library = sample_descriptor("context.sliding_window");
        library["library"] = json!(true);
        library["process"] = json!(false);
        fs::write(temp.0.join("library.lp"), pack(&library, None)).unwrap();
        fs::write(
            temp.0.join("reader.lp"),
            pack(&sample_descriptor("tools.read"), None),
        )
        .unwrap();
        let index = PluginIndex::scan(&temp.0).unwrap();
        assert!(index.get("tools.read").is_ok());
        assert!(index.get("context.sliding_window").is_err());
    }

    #[test]
    fn private_section_is_the_only_effective_value() {
        let temp = Temp::new();
        let descriptor_bytes = serde_json::to_vec(&sample_descriptor("tools.private")).unwrap();
        let program = encode_archive(&[("entry.js", b"export {}\n")]);
        let packed = encode_lp(&[
            (SECTION_DESCRIPTOR, REQUIRED, descriptor_bytes),
            (SECTION_PROGRAM, REQUIRED, program),
            (
                SECTION_PRIVATE,
                0,
                br#"{"profiles":{"id":"private"}}"#.to_vec(),
            ),
        ]);
        fs::write(temp.0.join("policy.lp"), packed).unwrap();
        let package = PluginIndex::scan(&temp.0)
            .unwrap()
            .get("tools.private")
            .unwrap()
            .clone();
        assert!(package.descriptor.get("private").is_none());
        assert_eq!(package.private["profiles"]["id"], "private");
    }
}
