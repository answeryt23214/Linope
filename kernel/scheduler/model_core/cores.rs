use super::{
    book::Book,
    model::{Model, ModelCard, ModelDriver, Notice},
};
use crate::{KernelError, Result};
use serde_json::{Value, json};
use std::sync::{Arc, Mutex};

pub struct Cores {
    models: Mutex<Vec<Arc<Model>>>,
    driver: Arc<dyn ModelDriver>,
}
impl Cores {
    pub fn new(count: usize, driver: Arc<dyn ModelDriver>) -> Result<Self> {
        let pool = Self {
            models: Mutex::new(Vec::new()),
            driver,
        };
        pool.set_count(count)?;
        Ok(pool)
    }
    pub fn count(&self) -> usize {
        self.models.lock().expect("core pool poisoned").len()
    }
    pub fn models(&self) -> Vec<Arc<Model>> {
        self.models.lock().expect("core pool poisoned").clone()
    }
    pub fn model(&self) -> Arc<Model> {
        self.models()[0].clone()
    }
    pub fn context_limit(&self) -> usize {
        self.model().context_limit()
    }
    pub fn model_for(&self, core: usize) -> Result<Arc<Model>> {
        self.models
            .lock()
            .expect("core pool poisoned")
            .get(core)
            .cloned()
            .ok_or_else(|| KernelError::value(format!("Unknown model core: {core}")))
    }
    pub fn busy(&self) -> bool {
        self.models().iter().any(|model| model.busy())
    }
    pub fn free_ids(&self, book: &Book) -> Vec<usize> {
        let used = book.using_cores();
        self.models()
            .iter()
            .enumerate()
            .filter(|(index, model)| !used.contains(index) && !model.busy())
            .map(|(index, _)| index)
            .collect()
    }
    pub fn set_count(&self, count: usize) -> Result<Value> {
        if count < 1 {
            return Err(KernelError::value("Model core count must be at least 1"));
        }
        let mut models = self.models.lock().expect("core pool poisoned");
        if models.iter().any(|model| model.busy()) {
            return Err(KernelError::runtime("model_busy"));
        }
        let card = models.first().and_then(|model| model.card());
        while models.len() < count {
            let model = Arc::new(Model::new(self.driver.clone()));
            if let Some(card) = &card {
                model.install_card(card.clone())?;
            }
            models.push(model);
        }
        models.truncate(count);
        Ok(info(&models))
    }
    pub fn use_card(
        &self,
        capability: &str,
        changes: &[(String, String)],
        env_file: &str,
    ) -> Result<Value> {
        if !capability
            .trim()
            .strip_prefix("model.")
            .is_some_and(|name| !name.is_empty())
        {
            return Err(KernelError::value(format!(
                "Unknown model card: {capability}"
            )));
        }
        let models = self.models.lock().expect("core pool poisoned");
        if models.iter().any(|model| model.busy()) {
            return Err(KernelError::runtime("model_busy"));
        }
        let current = models.first().and_then(|model| model.card());
        let card = if changes.is_empty()
            && current
                .as_ref()
                .is_some_and(|card| card.capability == capability.trim())
        {
            let mut card = current.unwrap();
            if !env_file.is_empty() {
                card.env_file = env_file.into();
            }
            card
        } else {
            self.driver.resolve_card(capability, changes, env_file)?
        };
        self.install(&models, card)?;
        Ok(info(&models))
    }
    fn install(&self, models: &[Arc<Model>], card: ModelCard) -> Result<()> {
        for model in models {
            model.install_card(card.clone())?;
        }
        Ok(())
    }
    /// Preserve the direct model-run path; this does not admit a new queued turn.
    pub fn run_linked(
        &self,
        body: &Value,
        on_notice: Option<Notice>,
        request_id: &str,
    ) -> Result<Value> {
        for model in self.models() {
            if model.busy() {
                continue;
            }
            match model.run_linked(body, on_notice.clone(), request_id) {
                Err(error) if error.code == "RuntimeError" && error.message == "model_busy" => {
                    continue;
                }
                result => return result,
            }
        }
        Err(KernelError::runtime("model_busy"))
    }
    pub fn run(&self, body: &Value, on_notice: Option<Notice>) -> Result<Value> {
        for model in self.models() {
            if model.busy() {
                continue;
            }
            match model.run(body, on_notice.clone()) {
                Err(error) if error.code == "RuntimeError" && error.message == "model_busy" => {
                    continue;
                }
                result => return result,
            }
        }
        Err(KernelError::runtime("model_busy"))
    }
    pub fn info(&self) -> Value {
        info(&self.models.lock().expect("core pool poisoned"))
    }
}
fn info(models: &[Arc<Model>]) -> Value {
    let mut value = models
        .first()
        .map_or_else(|| json!({"configured":false}), |model| model.info());
    value["cores"] = json!(models.len());
    value
}
