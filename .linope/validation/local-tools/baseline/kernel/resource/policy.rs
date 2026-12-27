//! Range policies are declarations. The kernel installs the intersection.
use super::resource_contract::ResourceRegistry;
use crate::process::declaration::ProcessDeclaration;
use crate::{KernelError, Object, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;

pub const CONTEXT_ACTIONS: &[&str] = &["search", "read"];

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RangeResource {
    pub kind: String,
    #[serde(default)]
    pub alias: String,
    #[serde(default)]
    pub operations: Vec<String>,
    #[serde(default)]
    pub share: bool,
    #[serde(default)]
    pub constraints: Object,
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct RangePolicy {
    pub id: String,
    pub version: u64,
    pub resources: Vec<RangeResource>,
}
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Provider {
    pub id: String,
    pub sha256: String,
}

#[derive(Debug, Clone)]
pub struct PolicyStore {
    pub ceiling: RangePolicy,
    pub requested: Option<RangePolicy>,
    pub provider: Option<Provider>,
    pub mode: Option<String>,
    pub independent: Option<RangePolicy>,
    pub installed: Option<RangePolicy>,
    pub sandbox_available: bool,
    pub version: u64,
    pub disabled: BTreeMap<String, String>,
}
impl PolicyStore {
    pub fn new(ceiling: RangePolicy) -> Self {
        Self {
            ceiling,
            requested: None,
            provider: None,
            mode: None,
            independent: None,
            installed: None,
            sandbox_available: false,
            version: 0,
            disabled: BTreeMap::new(),
        }
    }
    pub fn request_limit(&self) -> &RangePolicy {
        self.requested.as_ref().unwrap_or(&self.ceiling)
    }
    pub fn is_provider(&self, name: &str) -> bool {
        self.provider.as_ref().is_some_and(|p| p.id == name)
    }
    pub fn independent(&self) -> bool {
        self.provider.is_none() && self.version == 0 && !self.sandbox_available
    }
    pub fn disable_plugin(&mut self, capability: &str, reason: &str) {
        self.disabled.insert(capability.into(), reason.into());
    }
    pub fn plugin_reason(&self, capability: &str) -> Option<&str> {
        self.disabled.get(capability).map(String::as_str)
    }
    pub fn workspace_ceiling(workspace: &str) -> RangePolicy {
        let mut file = Object::new();
        file.insert("roots".into(), serde_json::json!([workspace]));
        Self::from_resources(
            "workspace-ceiling",
            vec![
                ops("memory", "", &["read", "append", "update", "delete"], true),
                ops("tool", "", &["discover", "call"], true),
                ops("network", "", &["send", "receive", "subscribe"], true),
                ops("sandbox", "policy", &["resolve"], false),
                RangeResource {
                    kind: "file".into(),
                    alias: "workspace".into(),
                    operations: vec![
                        "read".into(),
                        "write".into(),
                        "list".into(),
                        "stat".into(),
                        "mkdir".into(),
                    ],
                    share: true,
                    constraints: file,
                },
                ops("secret", "", &["resolve"], false),
                ops("model", "", &["discover", "call"], true),
                ops("process", "", &["view", "start", "stop"], true),
                ops("terminal", "", &["open", "read", "send", "close"], true),
            ],
        )
    }
    fn from_resources(id: &str, resources: Vec<RangeResource>) -> RangePolicy {
        RangePolicy {
            id: id.into(),
            version: 1,
            resources,
        }
    }
    /// A wider sandbox policy is rejected. Absence blocks new grants.
    pub fn install(&mut self, sandbox: RangePolicy) -> Result<u64> {
        if !self.sandbox_available {
            return Err(KernelError::new(
                "CapabilityNotConnected",
                "sandbox cannot grant or widen authorization while it is unavailable",
            ));
        }
        ensure_within(&sandbox, &self.ceiling)?;
        self.version += 1;
        let mut installed = sandbox;
        installed.version = self.version;
        self.installed = Some(installed);
        Ok(self.version)
    }
    pub fn converge(
        &self,
        requested: &[RangeResource],
        registry: &ResourceRegistry,
    ) -> Result<Vec<RangeResource>> {
        if self.independent() {
            let mut grants = Vec::new();
            for request in requested {
                if request.kind == "memory" && !request.share {
                    grants.extend(self.intersect(
                        std::slice::from_ref(request),
                        registry,
                        &self.ceiling,
                    )?);
                } else {
                    let admin = self.independent.as_ref().ok_or_else(|| {
                        KernelError::permission("Explicit administrator authorization required")
                    })?;
                    grants.extend(self.intersect(
                        std::slice::from_ref(request),
                        registry,
                        admin,
                    )?);
                }
            }
            return Ok(grants);
        }
        let Some(sandbox) = &self.installed else {
            return Err(KernelError::new(
                "CapabilityNotConnected",
                "sandbox cannot grant or widen authorization while it is unavailable",
            ));
        };
        if !self.sandbox_available {
            return Err(KernelError::new(
                "CapabilityNotConnected",
                "sandbox cannot grant or widen authorization while it is unavailable",
            ));
        }
        self.intersect(requested, registry, sandbox)
    }
    pub fn intersect(
        &self,
        requested: &[RangeResource],
        registry: &ResourceRegistry,
        sandbox: &RangePolicy,
    ) -> Result<Vec<RangeResource>> {
        let mut granted = Vec::new();
        for request in requested {
            let ceiling = find_range(&self.ceiling, request).ok_or_else(|| {
                KernelError::permission(format!(
                    "Requested resource is outside the administrative ceiling: {}",
                    request.kind
                ))
            })?;
            let allowed = find_range(sandbox, request).ok_or_else(|| {
                KernelError::permission(format!(
                    "Requested resource is outside the sandbox range: {}",
                    request.kind
                ))
            })?;
            registry.require(&request.kind)?;
            let mut operations = Vec::new();
            for operation in &request.operations {
                registry.validate_operation(&request.kind, operation)?;
                if ceiling.operations.iter().any(|item| item == operation)
                    && allowed.operations.iter().any(|item| item == operation)
                {
                    operations.push(operation.clone());
                }
            }
            if operations.is_empty() {
                return Err(KernelError::permission(format!(
                    "No authorized operation remains for {}",
                    request.kind
                )));
            }
            if request.share && !ceiling.share {
                return Err(KernelError::permission(format!(
                    "{} cannot be shared under the administrative ceiling",
                    request.kind
                )));
            }
            ensure_constraints(&request.constraints, &ceiling.constraints)?;
            ensure_constraints(&allowed.constraints, &ceiling.constraints)?;
            granted.push(RangeResource {
                kind: request.kind.clone(),
                alias: request.alias.clone(),
                operations,
                share: request.share && allowed.share && ceiling.share,
                constraints: intersect_constraints(
                    &intersect_constraints(&ceiling.constraints, &allowed.constraints)?,
                    &request.constraints,
                )?,
            });
        }
        Ok(granted)
    }
}

fn ops(kind: &str, alias: &str, operations: &[&str], share: bool) -> RangeResource {
    RangeResource {
        kind: kind.into(),
        alias: alias.into(),
        operations: operations.iter().map(|item| (*item).into()).collect(),
        share,
        constraints: Object::new(),
    }
}
pub fn ensure_within(sandbox: &RangePolicy, ceiling: &RangePolicy) -> Result<()> {
    let mut slots = std::collections::BTreeSet::new();
    for item in &sandbox.resources {
        if !slots.insert((&item.kind, &item.alias)) {
            return Err(KernelError::value("Duplicate policy range"));
        }
        let Some(limit) = find_range(ceiling, item) else {
            return Err(KernelError::permission(format!(
                "Sandbox policy exceeds the administrative ceiling: {}",
                item.kind
            )));
        };
        for operation in &item.operations {
            if !limit.operations.iter().any(|allowed| allowed == operation) {
                return Err(KernelError::permission(format!(
                    "Sandbox policy exceeds the administrative ceiling: {} {operation}",
                    item.kind
                )));
            }
        }
        if item.share && !limit.share {
            return Err(KernelError::permission(
                "Sharing exceeds administrative ceiling",
            ));
        }
        ensure_constraints(&item.constraints, &limit.constraints)?;
        intersect_constraints(&limit.constraints, &item.constraints)?;
    }
    Ok(())
}
fn find_range<'a>(policy: &'a RangePolicy, item: &RangeResource) -> Option<&'a RangeResource> {
    policy
        .resources
        .iter()
        .find(|r| r.kind == item.kind && r.alias == item.alias)
        .or_else(|| {
            policy
                .resources
                .iter()
                .find(|r| r.kind == item.kind && r.alias.is_empty())
        })
}
fn ensure_constraints(requested: &Object, ceiling: &Object) -> Result<()> {
    for key in ["names", "paths", "targets", "tools"] {
        if let (Some(value), Some(allowed)) = (requested.get(key), ceiling.get(key)) {
            let limit = list(allowed)?;
            if list(value)?.iter().any(|entry| !limit.contains(entry)) {
                return Err(KernelError::permission(
                    "Requested constraints exceed range",
                ));
            }
        }
    }
    if let Some(raw) = requested.get("roots") {
        let roots = list(raw)?;
        for path in roots {
            let allowed = ceiling
                .get("roots")
                .map(list)
                .transpose()?
                .unwrap_or_default();
            if !allowed.iter().any(|root| within(root, path)) {
                return Err(KernelError::permission(
                    "File roots exceed the administrative ceiling",
                ));
            }
        }
    }
    Ok(())
}

fn list(value: &Value) -> Result<Vec<&str>> {
    value
        .as_array()
        .ok_or_else(|| KernelError::value("Invalid constraint list"))?
        .iter()
        .map(|s| {
            s.as_str()
                .filter(|s| !s.is_empty())
                .ok_or_else(|| KernelError::value("Invalid range entry"))
        })
        .collect()
}
fn within(root: &str, path: &str) -> bool {
    use crate::environment::mount::{canonical, inside};
    let root = std::path::Path::new(root);
    let path = std::path::Path::new(path);
    root.is_absolute()
        && path.is_absolute()
        && canonical(root).is_ok_and(|r| canonical(path).is_ok_and(|p| inside(&r, &p)))
}
pub fn intersect_constraints(limit: &Object, requested: &Object) -> Result<Object> {
    let mut out = limit.clone();
    for (key, v) in requested {
        let value = match key.as_str() {
            "roots" | "names" | "targets" | "paths" | "tools" => {
                let values = list(v)?;
                if let Some(previous) = limit.get(key) {
                    let prev = list(previous)?;
                    let mut common = Vec::new();
                    for a in &values {
                        for b in &prev {
                            if a == b || key == "roots" && within(b, a) {
                                common.push(*a)
                            } else if key == "roots" && within(a, b) {
                                common.push(*b)
                            }
                        }
                    }
                    common.sort();
                    common.dedup();
                    serde_json::json!(common)
                } else {
                    v.clone()
                }
            }
            "mode" => {
                if !matches!(
                    v.as_str(),
                    Some("workspace-write" | "read-only" | "danger-full-access")
                ) {
                    return Err(KernelError::value("Invalid access mode"));
                }
                if limit.get(key).is_some_and(|x| {
                    x == "read-only" || x == "workspace-write" && v == "danger-full-access"
                }) {
                    continue;
                }
                v.clone()
            }
            "blocked" => {
                let obj = v
                    .as_object()
                    .ok_or_else(|| KernelError::value("Invalid blocked rules"))?;
                let mut merged = limit
                    .get(key)
                    .and_then(Value::as_object)
                    .cloned()
                    .unwrap_or_default();
                for (k, x) in obj {
                    if !matches!(k.as_str(), "names" | "parts" | "prefixes" | "suffixes") {
                        return Err(KernelError::value("Invalid blocked key"));
                    }
                    let mut all = list(x)?;
                    if let Some(prev) = merged.get(k) {
                        all.extend(list(prev)?);
                    }
                    all.sort();
                    all.dedup();
                    let value = serde_json::json!(all);
                    merged.insert(k.clone(), value);
                }
                Value::Object(merged)
            }
            _ => {
                return Err(KernelError::permission(format!(
                    "Unsupported constraint: {key}"
                )));
            }
        };
        out.insert(key.clone(), value);
    }
    Ok(out)
}

pub fn requested_ranges(declaration: &ProcessDeclaration) -> Vec<RangeResource> {
    declaration
        .resources
        .iter()
        .map(|claim| RangeResource {
            kind: claim.kind.clone(),
            alias: claim.alias.clone(),
            operations: claim.operations.clone(),
            share: claim.share,
            constraints: {
                let mut constraints = claim.constraints.clone();
                if claim.kind == "process"
                    && let Some(id) = claim
                        .identity
                        .get("id")
                        .and_then(Value::as_str)
                        .filter(|v| *v != "*")
                {
                    constraints
                        .entry("targets")
                        .or_insert_with(|| serde_json::json!([id]));
                }
                constraints
            },
        })
        .collect()
}
