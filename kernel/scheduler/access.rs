//! The single authorization boundary for resource memory operations.
use super::memory_space::{
    ContextRef, PointerSpace, authorize_resource, authorize_selector, classes_of, outside,
};
use crate::resource::{
    definition::ResourceGrant,
    memory::{
        backends::{PromptSection, SystemWrite},
        footprint::{context_limit_for, footprint},
        runtime::{Holders, now},
    },
    pool::ResourcePool,
};
use crate::{KernelError, Result};
use serde_json::{Value, json};
use std::collections::BTreeMap;

pub fn memory_grant(grants: &[ResourceGrant]) -> Option<&ResourceGrant> {
    grants.iter().find(|grant| grant.kind == "memory")
}
pub fn address_scope(grants: &[ResourceGrant]) -> String {
    memory_grant(grants)
        .and_then(|grant| {
            grant
                .identity()
                .get("scope")
                .and_then(Value::as_str)
                .map(str::to_owned)
        })
        .unwrap_or_default()
}
pub fn memory_entity(grants: &[ResourceGrant]) -> &str {
    memory_grant(grants).map_or("", |grant| grant.resource_id.as_str())
}
pub fn admit(grants: &[ResourceGrant], scope: &str) -> Result<()> {
    if scope.is_empty() || scope != address_scope(grants) {
        return Err(outside());
    }
    Ok(())
}
pub fn visible_classes(grant: &ResourceGrant) -> Result<Vec<String>> {
    classes_of(grant)
}
fn entity_id(pool: &ResourcePool, grants: &[ResourceGrant]) -> Result<Option<String>> {
    let Some(grant) = memory_grant(grants) else {
        return Ok(None);
    };
    authorize_resource(grants, &grant.resource_id)?;
    Ok(pool
        .store
        .entity(&grant.resource_id)
        .map(|entity| entity.resource_id.clone()))
}
fn holders(pool: &ResourcePool, id: &str) -> Result<Holders> {
    let mut holders = Vec::new();
    for (pid, grants) in pool.all_grants() {
        for grant in grants
            .iter()
            .filter(|grant| grant.resource_id == id && grant.kind == "memory")
        {
            holders.push((pid.to_string(), classes_of(grant)?));
        }
    }
    Ok(holders)
}
fn holder_id(pool: &ResourcePool, grant: &ResourceGrant) -> String {
    pool.all_grants()
        .iter()
        .find(|(_, grants)| grants.iter().any(|item| item.handle == grant.handle))
        .map(|(pid, _)| pid.to_string())
        .unwrap_or_default()
}
pub fn memory_system(pool: &mut ResourcePool, grants: &[ResourceGrant]) -> Result<String> {
    let Some(grant) = memory_grant(grants) else {
        return Ok(String::new());
    };
    if !classes_of(grant)?.iter().any(|name| name == "system") {
        return Ok(String::new());
    }
    match entity_id(pool, grants)? {
        None => Ok(String::new()),
        Some(id) => pool.store.memory.system_text(&id),
    }
}
pub fn take_expired_sections(
    pool: &mut ResourcePool,
    grants: &[ResourceGrant],
) -> Result<Vec<PromptSection>> {
    Ok(match entity_id(pool, grants)? {
        None => Vec::new(),
        Some(id) => pool.store.memory.take_expired(&id),
    })
}
pub(crate) fn prompt_grant(grants: &[ResourceGrant]) -> Result<&ResourceGrant> {
    let grant = memory_grant(grants).ok_or_else(outside)?;
    if !grant.allows("read")
        || !grant.allows("append")
        || grant.share_mode != crate::resource::definition::ResourceShareMode::Exclusive
    {
        return Err(KernelError::permission(
            "Prompt files require private system memory with read and append",
        ));
    }
    PointerSpace::from_grants("", grants)?.require("system", None)?;
    Ok(grant)
}
pub fn keep_memory_system(
    pool: &mut ResourcePool,
    grants: &[ResourceGrant],
    text: &str,
    name: &str,
    place: Option<usize>,
    replace: bool,
    until: &str,
) -> Result<()> {
    let id = entity_id(pool, grants)?
        .ok_or_else(|| KernelError::runtime("This process has no memory"))?;
    let scope = address_scope(grants);
    admit(grants, &scope)?;
    let grant = prompt_grant(grants)?;
    let writer = holder_id(pool, grant);
    let holders = holders(pool, &id)?;
    pool.store.memory.write_system(
        &id,
        &holders,
        &writer,
        SystemWrite {
            scope: &scope,
            name,
            text,
            place,
            replace,
            when: &now(),
            until,
        },
    )
}
pub fn remember_turn_pair(
    pool: &mut ResourcePool,
    grants: &[ResourceGrant],
    question: &str,
    answer: &str,
    trace: crate::resource::memory::records::TraceMeta,
) -> Result<()> {
    let Some(grant) = memory_grant(grants) else {
        return Ok(());
    };
    if !grant.allows("append") {
        return Ok(());
    }
    let id = entity_id(pool, grants)?.ok_or_else(outside)?;
    let scope = address_scope(grants);
    admit(grants, &scope)?;
    PointerSpace::from_grants("", grants)?.require("message", None)?;
    let holders = holders(pool, &id)?;
    pool.store.memory.append_turn(
        &id,
        &holders,
        crate::resource::memory::backends::TurnWrite {
            scope: &scope,
            question,
            answer,
            when: &now(),
            trace,
        },
    )
}
pub fn remember(
    pool: &mut ResourcePool,
    grants: &[ResourceGrant],
    kind: &str,
    content: &str,
    state: &str,
) -> Result<Option<String>> {
    remember_with_trace(pool, grants, kind, content, state, None)
}
pub fn remember_with_trace(
    pool: &mut ResourcePool,
    grants: &[ResourceGrant],
    kind: &str,
    content: &str,
    state: &str,
    trace: Option<crate::resource::memory::records::TraceMeta>,
) -> Result<Option<String>> {
    let class = crate::resource::memory::records::class_of(kind)?;
    if !state.is_empty() && !crate::resource::memory::records::STATES.contains(&state) {
        return Err(KernelError::value(format!("Unknown state: {state}")));
    }
    let Some(id) = entity_id(pool, grants)? else {
        return Ok(None);
    };
    let scope = address_scope(grants);
    admit(grants, &scope)?;
    PointerSpace::from_grants("", grants)?.require(class, None)?;
    let writer = holder_id(pool, memory_grant(grants).unwrap());
    let holders = holders(pool, &id)?;
    pool.store
        .memory
        .append(
            &id,
            &holders,
            &writer,
            crate::resource::memory::backends::Append {
                scope: &scope,
                kind,
                content,
                row_state: state,
                when: &now(),
                trace,
            },
        )
        .map(Some)
}
pub fn latest_seq(pool: &mut ResourcePool, grants: &[ResourceGrant]) -> Result<u64> {
    match entity_id(pool, grants)? {
        None => Ok(0),
        Some(id) => pool.store.memory.latest_seq(&id),
    }
}
pub fn memory_contents(
    pool: &mut ResourcePool,
    grants: &[ResourceGrant],
    selector: &str,
) -> Result<Option<Value>> {
    if memory_grant(grants).is_some_and(|g| !g.allows("read")) {
        return if selector.is_empty() {
            Ok(None)
        } else {
            Err(outside())
        };
    }
    let Some(id) = entity_id(pool, grants)? else {
        return Ok(None);
    };
    let scope = address_scope(grants);
    admit(grants, &scope)?;
    let parsed = authorize_selector(grants, selector)?;
    let space = PointerSpace::from_grants("", grants)?;
    let foreign: BTreeMap<_, _> = space
        .pointers
        .into_iter()
        .filter(|pointer| {
            !pointer.resource_id.is_empty()
                && grants
                    .iter()
                    .any(|g| g.handle == pointer.handle && g.allows("read"))
        })
        .map(|pointer| (pointer.scope.clone(), (pointer.resource_id, pointer.scope)))
        .collect();
    let pid = holder_id(pool, memory_grant(grants).unwrap());
    let rows = pool
        .store
        .memory
        .contents(&id, &scope, &pid, &parsed, &foreign)?;
    let system = rows
        .iter()
        .find(|row| row["real"] == "system")
        .and_then(|row| row["content"].as_str())
        .unwrap_or("");
    Ok(Some(json!({"system":system,"items":rows})))
}
pub fn prompt_budget(
    pool: &mut ResourcePool,
    grants: &[ResourceGrant],
    page: &Value,
    context_limit: i64,
) -> Result<usize> {
    let system = memory_system(pool, grants)?;
    let size = footprint(
        context_limit_for(context_limit),
        &system,
        "",
        &python_spaced_json(page),
        "",
    );
    if size.over_hard_limit() {
        return Err(KernelError::new("ContextCapacity", "context_capacity"));
    }
    Ok(size.available().max(0) as usize)
}
fn pointer_value(
    row: &crate::resource::memory::records::MemoryRow,
    reference: &ContextRef,
) -> Value {
    json!({
        "resource_id": reference.resource_id,
        "real": row.real,
        "version": row.version,
        "content": row.content,
        "address": reference.address,
        "kind": row.kind,
    })
}
pub fn read_pointer(
    pool: &mut ResourcePool,
    grants: &[ResourceGrant],
    reference: &ContextRef,
    archived: Option<&str>,
) -> Result<Value> {
    let readable: Vec<_> = grants
        .iter()
        .filter(|g| g.allows("read"))
        .cloned()
        .collect();
    let pointer = authorize_resource(&readable, &reference.resource_id)?;
    let row = read_resolved(pool, reference, archived)?;
    let class = if row["archived"] == true {
        // The archived address is taken from the sealed index, never the request.
        reference
            .address
            .split('/')
            .find(|s| super::memory_space::CLASSES.contains(s))
            .ok_or_else(outside)?
    } else {
        crate::resource::memory::records::class_of(row["kind"].as_str().unwrap_or(""))?
    };
    if !pointer.classes.iter().any(|name| name == class) {
        return Err(outside());
    }
    Ok(row)
}
pub fn read_resolved(
    pool: &mut ResourcePool,
    reference: &ContextRef,
    archived: Option<&str>,
) -> Result<Value> {
    if let Some(text) = archived {
        return Ok(json!({
            "resource_id": reference.resource_id,
            "real": reference.real_record_id,
            "version": reference.version,
            "content": text,
            "address": reference.address,
            "archived": true,
        }));
    }
    if let Some(row) = pool
        .store
        .memory
        .row(&reference.resource_id, &reference.real_record_id)?
        && (reference.version == 0 || row.version == reference.version)
    {
        return Ok(pointer_value(&row, reference));
    }
    if reference.version != 0
        && let Some(row) = pool.store.memory.historical(
            &reference.resource_id,
            &reference.real_record_id,
            reference.version,
        )?
    {
        return Ok(pointer_value(&row, reference));
    }
    Err(KernelError::value("The archived version is not available"))
}
pub fn refs_from_read(
    resource_id: &str,
    value: &Value,
    pid: i64,
    instance_id: &str,
    task_id: &str,
    request_id: &str,
) -> Vec<ContextRef> {
    value["items"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|item| ContextRef {
            resource_id: resource_id.into(),
            real_record_id: item["real"].as_str().unwrap_or("").into(),
            version: item["version"].as_u64().unwrap_or(0),
            address: item["address"].as_str().unwrap_or("").into(),
            pid,
            instance_id: instance_id.into(),
            task_id: task_id.into(),
            request_id: request_id.into(),
            content: item["content"].as_str().unwrap_or("").into(),
        })
        .collect()
}
/// json.dumps uses spaces after separators; those characters affect token budgets.
pub fn python_spaced_json(value: &Value) -> String {
    match value {
        Value::Array(items) => format!(
            "[{}]",
            items
                .iter()
                .map(python_spaced_json)
                .collect::<Vec<_>>()
                .join(", ")
        ),
        Value::Object(items) => format!(
            "{{{}}}",
            items
                .iter()
                .map(|(key, value)| format!(
                    "{}: {}",
                    serde_json::to_string(key).unwrap(),
                    python_spaced_json(value)
                ))
                .collect::<Vec<_>>()
                .join(", ")
        ),
        _ => crate::resource::compile::python_json(value),
    }
}
