use super::{
    definition::{ResourceDefinition, ResourceShareMode, slot},
    policy::RangeResource,
    resource_contract::ResourceRegistry,
};
use crate::process::declaration::{ProcessDeclaration, ResourceClaim};
use crate::{KernelError, Object, Result};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Default)]
pub struct InstanceStamp {
    pub instance_id: String,
    pub generation: u64,
    pub policy_version: u64,
}
#[derive(Debug, Clone)]
pub struct CompiledResource {
    pub kind: String,
    pub alias: String,
    pub resource_id: String,
    pub identity: Object,
    pub call_params: Object,
    pub share_mode: ResourceShareMode,
    pub share_granted: bool,
    pub operations: Vec<String>,
    pub constraints: Object,
    pub instance_id: String,
    pub generation: u64,
    pub policy_version: u64,
}

/// Python's compact, sorted, non-ASCII-escaped JSON is part of entity identity.
pub fn entity_key(kind: &str, identity: &Object, pid: Option<i64>) -> String {
    let mut body = json!({"kind":kind,"identity":identity});
    if let Some(pid) = pid {
        body["pid"] = json!(pid);
    }
    format!("{:x}", Sha256::digest(python_json(&body).as_bytes()))
}
pub fn entity_key_for_instance(
    kind: &str,
    identity: &Object,
    pid: Option<i64>,
    instance_id: &str,
    generation: u64,
) -> String {
    if instance_id.is_empty() {
        return entity_key(kind, identity, pid);
    }
    let mut body =
        json!({"generation":generation,"identity":identity,"instance_id":instance_id,"kind":kind});
    if let Some(pid) = pid {
        body["pid"] = json!(pid);
    }
    format!("{:x}", Sha256::digest(python_json(&body).as_bytes()))
}

pub fn python_json(value: &Value) -> String {
    match value {
        Value::Object(values) => {
            let ordered: BTreeMap<_, _> = values.iter().collect();
            format!(
                "{{{}}}",
                ordered
                    .into_iter()
                    .map(|(key, value)| format!(
                        "{}:{}",
                        serde_json::to_string(key).unwrap(),
                        python_json(value)
                    ))
                    .collect::<Vec<_>>()
                    .join(",")
            )
        }
        Value::Array(values) => format!(
            "[{}]",
            values.iter().map(python_json).collect::<Vec<_>>().join(",")
        ),
        Value::Number(number) if number.is_f64() => python_float(&number.to_string()),
        _ => serde_json::to_string(value).expect("JSON value"),
    }
}

fn python_float(text: &str) -> String {
    let negative = text.starts_with('-');
    let unsigned = text.trim_start_matches('-');
    let (mantissa, explicit) = unsigned
        .split_once(['e', 'E'])
        .map_or((unsigned, 0), |(m, e)| (m, e.parse::<i32>().unwrap()));
    let point = mantissa.find('.').unwrap_or(mantissa.len()) as i32;
    let digits = mantissa.replace('.', "");
    let Some(first) = digits.find(|ch| ch != '0') else {
        return if negative { "-0.0" } else { "0.0" }.into();
    };
    let exponent = explicit + point - first as i32 - 1;
    let digits = digits[first..].trim_end_matches('0');
    let sign = if negative { "-" } else { "" };
    if !(-4..16).contains(&exponent) {
        let tail = if digits.len() > 1 {
            format!(".{}", &digits[1..])
        } else {
            String::new()
        };
        format!(
            "{sign}{}{tail}e{}{:02}",
            &digits[..1],
            if exponent < 0 { "-" } else { "+" },
            exponent.abs()
        )
    } else if exponent < 0 {
        format!("{sign}0.{}{digits}", "0".repeat((-exponent - 1) as usize))
    } else {
        let point = exponent as usize + 1;
        if point >= digits.len() {
            format!("{sign}{digits}{}.0", "0".repeat(point - digits.len()))
        } else {
            format!("{sign}{}.{}", &digits[..point], &digits[point..])
        }
    }
}

pub fn compile_stamped(
    declaration: &ProcessDeclaration,
    pid: i64,
    shared: &[String],
    registry: &ResourceRegistry,
    stamp: &InstanceStamp,
) -> Result<Vec<CompiledResource>> {
    compile_resources(
        declaration,
        &declaration.resource_definitions(),
        pid,
        shared,
        registry,
        stamp,
    )
}
pub fn compile_declaration(
    declaration: &ProcessDeclaration,
    pid: i64,
    shared: &[String],
    registry: &ResourceRegistry,
) -> Result<Vec<CompiledResource>> {
    compile_resources(
        declaration,
        &declaration.resource_definitions(),
        pid,
        shared,
        registry,
        &InstanceStamp::default(),
    )
}
pub fn compile_resources(
    declaration: &ProcessDeclaration,
    requirements: &[ResourceDefinition],
    pid: i64,
    shared: &[String],
    registry: &ResourceRegistry,
    stamp: &InstanceStamp,
) -> Result<Vec<CompiledResource>> {
    let mut claims = BTreeMap::new();
    for claim in &declaration.resources {
        let key = slot(&claim.kind, &claim.alias);
        if claims.insert(key.clone(), claim).is_some() {
            return Err(KernelError::value(format!(
                "Duplicate resource claim for {key}"
            )));
        }
    }
    let declared: BTreeSet<_> = claims.keys().cloned().collect();
    let required: BTreeSet<_> = requirements
        .iter()
        .filter(|need| need.required)
        .map(|need| slot(&need.kind, &need.alias))
        .collect();
    let missing: Vec<_> = required.difference(&declared).map(String::as_str).collect();
    if !missing.is_empty() {
        return Err(KernelError::value(format!(
            "Declaration is missing required resources: {}",
            missing.join(", ")
        )));
    }
    let allowed: BTreeSet<_> = requirements
        .iter()
        .map(|need| slot(&need.kind, &need.alias))
        .collect();
    let unknown: Vec<_> = declared.difference(&allowed).map(String::as_str).collect();
    if !unknown.is_empty() {
        return Err(KernelError::value(format!(
            "Capability received undeclared resources: {}",
            unknown.join(", ")
        )));
    }
    let mut compiled = Vec::new();
    for need in requirements {
        let key = slot(&need.kind, &need.alias);
        let Some(claim) = claims.get(&key) else {
            continue;
        };
        let sharing = shared.iter().any(|item| {
            item == &key
                || item == &need.kind
                    && requirements
                        .iter()
                        .filter(|row| row.kind == need.kind)
                        .count()
                        == 1
        });
        registry.validate_claim(&need.kind, &claim.identity, sharing)?;
        for operation in &claim.operations {
            registry.validate_operation(&need.kind, operation)?;
        }
        let private_pid = (!sharing).then_some(pid);
        compiled.push(CompiledResource {
            kind: need.kind.clone(),
            alias: claim.alias.clone(),
            resource_id: entity_key_for_instance(
                &need.kind,
                &claim.identity,
                private_pid,
                if sharing { "" } else { &stamp.instance_id },
                if sharing { 0 } else { stamp.generation },
            ),
            identity: claim.identity.clone(),
            call_params: claim.call_params.clone(),
            share_mode: if sharing {
                ResourceShareMode::Shared
            } else {
                ResourceShareMode::Exclusive
            },
            share_granted: sharing,
            operations: claim.operations.clone(),
            constraints: claim.constraints.clone(),
            instance_id: stamp.instance_id.clone(),
            generation: stamp.generation,
            policy_version: if need.kind == "memory" && !claim.share {
                0
            } else {
                stamp.policy_version
            },
        });
    }
    Ok(compiled)
}

fn grant_matches(claim: &ResourceClaim, granted: &[RangeResource]) -> bool {
    granted
        .iter()
        .any(|g| g.kind == claim.kind && g.alias == claim.alias && !g.operations.is_empty())
}

pub fn compile_granted(
    declaration: &ProcessDeclaration,
    pid: i64,
    granted: &[RangeResource],
    stamp: &InstanceStamp,
) -> Result<Vec<CompiledResource>> {
    let mut narrowed = declaration.clone();
    narrowed
        .resources
        .retain(|claim| grant_matches(claim, granted));
    for claim in &mut narrowed.resources {
        if let Some(grant) = granted
            .iter()
            .find(|item| item.kind == claim.kind && item.alias == claim.alias)
        {
            claim.operations = grant.operations.clone();
            if !grant.constraints.is_empty() {
                claim.constraints = grant.constraints.clone();
            }
        }
    }
    let shared: Vec<_> = granted
        .iter()
        .filter(|item| item.share)
        .map(|item| slot(&item.kind, &item.alias))
        .collect();
    compile_stamped(&narrowed, pid, &shared, &ResourceRegistry::default(), stamp)
}

pub fn bootstrap_compiled(
    capability: &str,
    pid: i64,
    stamp: &InstanceStamp,
) -> Result<Vec<CompiledResource>> {
    let declaration = ProcessDeclaration {
        capability: capability.into(),
        resources: vec![ResourceClaim {
            kind: "sandbox".into(),
            alias: "policy".into(),
            identity: json!({"root": "policy"})
                .as_object()
                .cloned()
                .unwrap_or_default(),
            call_params: Object::new(),
            operations: vec!["resolve".into()],
            constraints: Object::new(),
            share: false,
        }],
        settings: Object::new(),
    };
    compile_stamped(&declaration, pid, &[], &ResourceRegistry::default(), stamp)
}
