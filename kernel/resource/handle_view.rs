use super::definition::{ResourceDefinition, ResourceGrant, validate_grants};
use crate::{KernelError, Object, Result};
use chrono::Utc;
use serde_json::{Value, json};

#[derive(Clone)]
pub struct ResourceContext {
    pub pid: i64,
    pub capability_id: String,
    pub grants: Vec<ResourceGrant>,
    pub created_at: String,
    pub settings: Object,
}
impl ResourceContext {
    pub fn create(
        pid: i64,
        capability_id: &str,
        requirements: &[ResourceDefinition],
        grants: Vec<ResourceGrant>,
        settings: Object,
    ) -> Result<Self> {
        validate_grants(requirements, &grants)?;
        Ok(Self {
            pid,
            capability_id: capability_id.into(),
            grants,
            created_at: Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Micros, false),
            settings,
        })
    }
    pub fn payload(&self) -> Value {
        json!({"pid":self.pid,"capability_id":self.capability_id,"created_at":self.created_at,"grants":self.grants.iter().map(ResourceGrant::process_payload).collect::<Vec<_>>(),"settings":self.settings})
    }
    pub fn from_payload(payload: &Value) -> Result<Self> {
        let pid = payload["pid"]
            .as_i64()
            .ok_or_else(|| KernelError::value("Missing pid"))?;
        let grants = payload["grants"]
            .as_array()
            .map_or(Ok(Vec::new()), |items| {
                items
                    .iter()
                    .map(|item| {
                        Ok(ResourceGrant {
                            kind: item["kind"]
                                .as_str()
                                .ok_or_else(|| KernelError::value("Missing resource kind"))?
                                .into(),
                            alias: item["alias"].as_str().unwrap_or("").into(),
                            handle: item["handle"]
                                .as_str()
                                .ok_or_else(|| KernelError::value("Missing resource handle"))?
                                .into(),
                            call_params: item["call_params"]
                                .as_object()
                                .cloned()
                                .unwrap_or_default(),
                            operations: item["operations"]
                                .as_array()
                                .map(|items| {
                                    items
                                        .iter()
                                        .filter_map(|value| value.as_str().map(str::to_owned))
                                        .collect()
                                })
                                .unwrap_or_default(),
                            ..Default::default()
                        })
                    })
                    .collect::<Result<Vec<_>>>()
            })?;
        Ok(Self {
            pid,
            capability_id: payload["capability_id"].as_str().unwrap_or("").into(),
            created_at: payload["created_at"].as_str().unwrap_or("").into(),
            settings: payload["settings"].as_object().cloned().unwrap_or_default(),
            grants,
        })
    }
}
