//! Service IDs persist in the workspace. Membership is bound to the live
//! instance IDs of this kernel, so a reused logical PID cannot inherit work.
use crate::{KernelError, Result, process::instance::Instance, services::collection::ServiceBook};
use serde_json::{Value, json};
use std::{collections::BTreeMap, path::Path};

#[derive(Default)]
pub(crate) struct Groups(BTreeMap<i64, Vec<String>>);
impl Groups {
    pub fn start(&mut self, workspace: &Path, members: &[Instance]) -> Result<Value> {
        let book = ServiceBook {
            path: workspace.join(".linope/services.json"),
        };
        let group = book.add_members(
            members.iter().map(|i| i.pid).collect(),
            members.iter().map(|i| i.instance_id.clone()).collect(),
        )?;
        self.0.insert(group.service_id, group.instances);
        let processes: Vec<_> = members
            .iter()
            .map(|i| json!({"pid":i.pid,"capability":i.capability}))
            .collect();
        Ok(json!({"service_id":group.service_id,"processes":processes}))
    }
    pub fn select(&self, id: i64, instances: &BTreeMap<String, Instance>) -> Result<Instance> {
        self.0
            .get(&id)
            .into_iter()
            .flatten()
            .filter_map(|key| instances.get(key))
            .filter(|i| i.ready)
            .min_by_key(|i| i.pid)
            .cloned()
            .ok_or_else(|| KernelError::value(format!("No open process for service: {id}")))
    }
    pub fn remove(&mut self, id: &str) {
        self.0.retain(|_, members| {
            members.retain(|key| key != id);
            !members.is_empty()
        });
    }
}
