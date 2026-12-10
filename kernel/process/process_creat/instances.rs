use crate::{KernelError, Result, process::declaration::ProcessDeclaration};
use serde_json::{Value, json};
use std::path::{Path, PathBuf};
#[derive(Debug, Clone)]
pub struct CapabilityDefinition {
    pub instance_id: String,
    pub module_paths: Vec<String>,
    pub entrypoint: String,
    pub argv: Vec<String>,
    pub secret_names: Vec<String>,
}
pub fn repo_root() -> Result<PathBuf> {
    if let Some(root) = std::env::var_os("LINOPE_ROOT") {
        return crate::environment::mount::canonical(Path::new(&root));
    }
    if let Ok(exe) = std::env::current_exe() {
        for parent in exe.ancestors().skip(1) {
            if parent.join("capability/programs.json").is_file() {
                return Ok(parent.into());
            }
        }
    }
    let root = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
    if root.join("capability/programs.json").is_file() {
        return Ok(root.into());
    }
    Err(KernelError::runtime(
        "Cannot locate capability table; set LINOPE_ROOT",
    ))
}
pub fn load_table(root: &Path) -> Result<Value> {
    let path = root.join("capability/programs.json");
    let text = std::fs::read_to_string(&path).map_err(|_| {
        KernelError::runtime(format!(
            "The capability table is missing: {}",
            path.display()
        ))
    })?;
    let table: Value = serde_json::from_str(&text)?;
    if !table.is_object() {
        return Err(KernelError::runtime("The capability table is unreadable"));
    }
    Ok(table)
}
pub fn described(
    root: &Path,
    name: &str,
    changes: &[(String, String)],
) -> Result<(ProcessDeclaration, CapabilityDefinition)> {
    let table = load_table(root)?;
    let row = table.get(name).filter(|v| v.is_object()).ok_or_else(|| {
        KernelError::new("KeyError", format!("Unknown capability instance '{name}'"))
    })?;
    let mut settings = row["settings"].as_object().cloned().unwrap_or_default();
    let allowed = row["changes"].as_array();
    for (topic, raw) in changes {
        if topic == "scope" {
            continue;
        }
        if !allowed.is_some_and(|xs| xs.iter().any(|v| v.as_str() == Some(topic))) {
            return Err(KernelError::value(format!("Unknown topic: {topic}")));
        }
        settings.insert(
            topic.clone(),
            serde_json::from_str(raw).unwrap_or(json!(raw)),
        );
    }
    let declaration = serde_json::from_value(
        json!({"capability":name,"resources":row["resources"].as_array().cloned().unwrap_or_default(),"settings":settings}),
    )?;
    let strings = |key: &str| {
        row[key]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_owned)
            .collect::<Vec<_>>()
    };
    Ok((
        declaration,
        CapabilityDefinition {
            instance_id: name.into(),
            module_paths: strings("module_paths")
                .iter()
                .map(|p| root.join(p).to_string_lossy().into())
                .collect(),
            entrypoint: row["entrypoint"].as_str().unwrap_or("load").into(),
            argv: strings("argv"),
            secret_names: strings("secret_names"),
        },
    ))
}
