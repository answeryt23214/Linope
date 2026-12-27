use super::declaration::*;
use crate::calculate::measure::{FALLBACK_CONTEXT_LIMIT, context_limit_from, count_tokens};
use crate::resource::memory::footprint::footprint;
use crate::resource::{
    compile::{compile_declaration, entity_key, python_json},
    definition::{ResourceDefinition, ResourceGrant, ResourceShareMode, validate_grants},
    handle_view::ResourceContext,
    pool::ResourcePool,
    resource_contract::ResourceContract,
};
use serde_json::{Value, json};
use std::sync::Arc;

#[test]
fn resource_keys_and_tokens_match_the_frozen_python_reference() {
    let fixture: Value =
        serde_json::from_str(include_str!("python_contract_fixture.json")).unwrap();
    for case in fixture["entity_keys"].as_array().unwrap() {
        let kind = case["kind"].as_str().unwrap();
        let identity = case["identity"].as_object().unwrap();
        let pid = case["pid"].as_i64();
        let mut body = json!({"kind":kind,"identity":identity});
        if let Some(pid) = pid {
            body["pid"] = json!(pid);
        }
        assert_eq!(
            python_json(&body),
            case["canonical"].as_str().unwrap(),
            "{case}"
        );
        assert_eq!(
            entity_key(kind, identity, pid),
            case["hash"].as_str().unwrap(),
            "{case}"
        );
    }
    for case in fixture["tokens"].as_array().unwrap() {
        assert_eq!(
            count_tokens(case["model"].as_str().unwrap(), &case["content"]),
            case["tokens"].as_u64().unwrap() as usize,
            "{case}"
        );
    }
}

fn declaration(scope: &str) -> ProcessDeclaration {
    serde_json::from_value(
        json!({"capability":"test","resources":[{"kind":"memory","identity":{"scope":scope}}]}),
    )
    .unwrap()
}
#[test]
fn explicit_share_is_required_and_parameters_do_not_change_identity() {
    let registry = Default::default();
    let mut decl = declaration("chat");
    let first = compile_declaration(&decl, 41, &[], &registry).unwrap();
    let second = compile_declaration(&decl, 42, &[], &registry).unwrap();
    assert_ne!(first[0].resource_id, second[0].resource_id);
    let shared = compile_declaration(&decl, 41, &["memory".into()], &registry).unwrap();
    decl.resources[0]
        .call_params
        .insert("space".into(), json!("message"));
    let same = compile_declaration(&decl, 42, &["memory".into()], &registry).unwrap();
    assert_eq!(shared[0].resource_id, same[0].resource_id);
    assert_eq!(shared[0].share_mode, ResourceShareMode::Shared);
}

#[test]
fn python_canonical_numbers_and_unicode_are_preserved() {
    let cases = [
        (1e-6, "1e-06"),
        (1e-4, "0.0001"),
        (1e16, "1e+16"),
        (1.0, "1.0"),
        (-0.0, "-0.0"),
        (1.23e-5, "1.23e-05"),
        (1000000000000000.0, "1000000000000000.0"),
    ];
    for (input, expected) in cases {
        assert_eq!(python_json(&json!(input)), expected);
    }
    let identity = json!({"scope":"中文😀","nested":{"z":false,"a":[null,1.0]}})
        .as_object()
        .unwrap()
        .clone();
    assert_eq!(
        python_json(&Value::Object(identity.clone())),
        "{\"nested\":{\"a\":[null,1.0],\"z\":false},\"scope\":\"中文😀\"}"
    );
    assert_eq!(entity_key("memory", &identity, None).len(), 64);
}

#[test]
fn grant_payload_does_not_disclose_entity_identity() {
    let grant = ResourceGrant {
        resource_id: "private".into(),
        kind: "memory".into(),
        handle: "handle".into(),
        metadata: json!({"identity":{"scope":"chat"}})
            .as_object()
            .unwrap()
            .clone(),
        ..Default::default()
    };
    assert_eq!(
        grant.process_payload(),
        json!({"alias":"","kind":"memory","handle":"handle","operations":[],"call_params":{}})
    );
    let context = ResourceContext::create(
        41,
        "test",
        &[ResourceDefinition::new("memory")],
        vec![grant],
        Default::default(),
    )
    .unwrap();
    let loaded = ResourceContext::from_payload(&context.payload()).unwrap();
    assert!(loaded.grants[0].resource_id.is_empty());
    let duplicated = vec![loaded.grants[0].clone(), loaded.grants[0].clone()];
    assert_eq!(
        validate_grants(&[], &duplicated).unwrap_err().message,
        "Resource grants must have unique handles"
    );
}

#[test]
fn shared_leases_survive_one_holder_and_old_handles_are_rejected() {
    let mut pool = ResourcePool::default();
    let compiled =
        compile_declaration(&declaration("chat"), 41, &["memory".into()], &pool.registry).unwrap();
    let first = pool.bind(41, "test", &compiled).unwrap();
    let second = pool.bind(42, "test", &compiled).unwrap();
    assert!(pool.authorize(&first[0].handle, 42).is_err());
    assert!(pool.release(41).unwrap().is_empty());
    assert_eq!(
        pool.store
            .entity(&compiled[0].resource_id)
            .unwrap()
            .refcount,
        1
    );
    assert!(pool.authorize(&first[0].handle, 41).is_err());
    pool.authorize(&second[0].handle, 42).unwrap();
    let revoked = pool.revoke(&second[0].handle).unwrap();
    assert_eq!(revoked.unloaded.len(), 1);
    assert_eq!(
        pool.store.entity(&compiled[0].resource_id).unwrap().status,
        "unloaded"
    );
    assert!(pool.authorize(&second[0].handle, 42).is_err());
}

#[test]
fn exclusive_reacquisition_advances_fencing_token() {
    let mut pool = ResourcePool::default();
    let compiled = compile_declaration(&declaration("chat"), 41, &[], &pool.registry).unwrap();
    let first = pool.bind(41, "test", &compiled).unwrap();
    assert_eq!(pool.store.active_for(41)[0].fencing_token, 1);
    pool.release(41).unwrap();
    let second = pool.bind(41, "test", &compiled).unwrap();
    assert_eq!(pool.store.active_for(41)[0].fencing_token, 2);
    assert_ne!(first[0].handle, second[0].handle);
    assert!(pool.authorize(&first[0].handle, 41).is_err());
}

#[test]
fn custom_kind_and_failed_loader_roll_back_leases() {
    let mut pool = ResourcePool::default();
    let mut contract = ResourceContract::new("custom", &["id"]);
    contract.open = Some(Arc::new(|_| {
        Err(crate::KernelError::runtime("load failed"))
    }));
    pool.registry.register(contract, false).unwrap();
    let decl: ProcessDeclaration = serde_json::from_value(json!({"capability":"test","resources":[{"kind":"memory","identity":{"scope":"chat"}},{"kind":"custom","identity":{"id":"one"}}]})).unwrap();
    let compiled = compile_declaration(&decl, 41, &[], &pool.registry).unwrap();
    assert_eq!(
        pool.bind(41, "test", &compiled).unwrap_err().message,
        "load failed"
    );
    assert!(pool.store.active_for(41).is_empty());
    // Failed activation leaves no live PID entry, even in the grant view.
    assert!(pool.grants_for(41).is_err());
    assert!(!pool.all_grants().contains_key(&41));
    assert_eq!(
        pool.store.entity(&compiled[0].resource_id).unwrap().status,
        "unloaded"
    );
}

#[test]
fn declaration_changes_are_validated_before_commit() {
    let registry = Default::default();
    let mut decl = declaration("chat");
    decl.stamp_memory_scope(&[("scope".into(), "room-2".into())])
        .unwrap();
    decl.stamp_memory_space(&[("space".into(), "message,artifact".into())])
        .unwrap();
    assert_eq!(decl.resources[0].identity["scope"], "room-2");
    assert!(
        decl.stamp_memory_scope(&[("scope".into(), "../escape".into())])
            .is_err()
    );
    let before = decl.clone();
    assert!(
        decl.append_chosen(&["network=net".into(), "memory=replace".into()], &registry)
            .is_err()
    );
    assert_eq!(decl, before);
}

#[test]
fn budgets_use_unicode_characters_and_reserve_output_room() {
    assert_eq!(count_tokens("model", &json!("中文😀abcdef")), 3);
    assert_eq!(count_tokens("", &json!("hello")), 0);
    assert_eq!(count_tokens("model", &json!("https://site/a.PNG?x=1")), 85);
    assert_eq!(
        context_limit_from(&json!({"context_limit":true})),
        FALLBACK_CONTEXT_LIMIT
    );
    let size = footprint(100, "1234", "12345678", "", "");
    assert_eq!(size.used(), 3);
    assert_eq!(size.available(), 83);
    assert!(footprint(10, &"a".repeat(40), "", "", "").over_hard_limit());
}
