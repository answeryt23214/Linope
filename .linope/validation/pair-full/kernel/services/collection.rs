use crate::{KernelError, Result};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{collections::BTreeSet, path::PathBuf};
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ServiceGroup {
    #[serde(rename = "id")]
    pub service_id: i64,
    pub pids: Vec<i64>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub instances: Vec<String>,
}
pub struct ServiceBook {
    pub path: PathBuf,
}
impl ServiceBook {
    pub fn groups(&self) -> Result<Vec<ServiceGroup>> {
        let raw = crate::resource::memory::backends::read_json(&self.path)?;
        let groups: Vec<ServiceGroup> =
            serde_json::from_value(raw.get("services").cloned().unwrap_or(json!([])))?;
        for group in &groups {
            if group.service_id <= 0
                || group.pids.is_empty()
                || group.pids.iter().any(|pid| *pid <= 0)
            {
                return Err(KernelError::value("A pid in the service list is invalid"));
            }
            if group.pids.iter().collect::<BTreeSet<_>>().len() != group.pids.len() {
                return Err(KernelError::value("The same pid was given twice"));
            }
        }
        Ok(groups)
    }
    pub fn get(&self, id: i64) -> Result<Option<ServiceGroup>> {
        Ok(self.groups()?.into_iter().find(|g| g.service_id == id))
    }
    pub fn add(&self, pids: Vec<i64>) -> Result<ServiceGroup> {
        self.add_members(pids, Vec::new())
    }
    pub(crate) fn add_members(
        &self,
        pids: Vec<i64>,
        instances: Vec<String>,
    ) -> Result<ServiceGroup> {
        if !instances.is_empty() && instances.len() != pids.len() {
            return Err(KernelError::value("Invalid service members"));
        }

        if pids.is_empty() || pids.iter().any(|pid| *pid <= 0) {
            return Err(KernelError::value(
                "A service must have at least one process",
            ));
        }
        if pids.iter().collect::<BTreeSet<_>>().len() != pids.len() {
            return Err(KernelError::value("The same pid was given twice"));
        }
        let mut groups = self.groups()?;
        let group = ServiceGroup {
            service_id: groups.iter().map(|g| g.service_id).max().unwrap_or(0) + 1,
            pids,
            instances,
        };
        groups.push(group.clone());
        crate::resource::memory::backends::replace_json(&self.path, &json!({"services":groups}))?;
        Ok(group)
    }
    pub fn contains(&self, pid: i64) -> Result<bool> {
        Ok(self.groups()?.iter().any(|g| g.pids.contains(&pid)))
    }
    pub fn payload(&self) -> Result<Value> {
        Ok(serde_json::to_value(self.groups()?)?)
    }
}
