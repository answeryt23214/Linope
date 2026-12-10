use super::{
    definition::{ResourceDefinition, ResourceShareMode},
    resource_contract::ResourceRegistry,
};
use crate::process::declaration::ProcessDeclaration;
use crate::{KernelError, Object, Result};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone)]
pub struct CompiledResource {
    pub kind: String,
    pub resource_id: String,
    pub identity: Object,
    pub call_params: Object,
    pub share_mode: ResourceShareMode,
    pub share_granted: bool,
}

/// Python's compact, sorted, non-ASCII-escaped JSON is part of entity identity.
pub fn entity_key(kind: &str, identity: &Object, pid: Option<i64>) -> String {
    let mut body = json!({"kind":kind,"identity":identity});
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
    )
}
pub fn compile_resources(
    declaration: &ProcessDeclaration,
    requirements: &[ResourceDefinition],
    pid: i64,
    shared: &[String],
    registry: &ResourceRegistry,
) -> Result<Vec<CompiledResource>> {
    let mut claims = BTreeMap::new();
    for claim in &declaration.resources {
        if claims.insert(&claim.kind, claim).is_some() {
            return Err(KernelError::value(format!(
                "Duplicate resource claim for {}",
                claim.kind
            )));
        }
    }
    let declared: BTreeSet<_> = claims.keys().copied().collect();
    let required: BTreeSet<_> = requirements
        .iter()
        .filter(|need| need.required)
        .map(|need| &need.kind)
        .collect();
    let missing: Vec<_> = required
        .difference(&declared)
        .map(|key| key.as_str())
        .collect();
    if !missing.is_empty() {
        return Err(KernelError::value(format!(
            "Declaration is missing required resources: {}",
            missing.join(", ")
        )));
    }
    let allowed: BTreeSet<_> = requirements.iter().map(|need| &need.kind).collect();
    let unknown: Vec<_> = declared
        .difference(&allowed)
        .map(|key| key.as_str())
        .collect();
    if !unknown.is_empty() {
        return Err(KernelError::value(format!(
            "Capability received undeclared resources: {}",
            unknown.join(", ")
        )));
    }
    let mut compiled = Vec::new();
    for need in requirements {
        let Some(claim) = claims.get(&need.kind) else {
            continue;
        };
        let sharing = shared.contains(&need.kind);
        registry.validate_claim(&need.kind, &claim.identity, sharing)?;
        compiled.push(CompiledResource {
            kind: need.kind.clone(),
            resource_id: entity_key(&need.kind, &claim.identity, (!sharing).then_some(pid)),
            identity: claim.identity.clone(),
            call_params: claim.call_params.clone(),
            share_mode: if sharing {
                ResourceShareMode::Shared
            } else {
                ResourceShareMode::Exclusive
            },
            share_granted: sharing,
        });
    }
    Ok(compiled)
}
