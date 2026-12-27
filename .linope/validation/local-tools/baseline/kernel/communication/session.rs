//! UI sessions, pending questions, and snapshot cursors.
use super::identity::Identity;
use crate::KernelError;
use serde_json::{Value, json};
use std::collections::BTreeMap;

#[derive(Debug, Clone)]
pub struct Session {
    pub id: String,
    pub role: String,
    pub instance_id: String,
    pub pid: i64,
    pub generation: u64,
    pub cursor: u64,
    pub last_file: String,
}
#[derive(Debug, Clone)]
pub struct Question {
    pub id: String,
    pub instance_id: String,
    pub prompt: Value,
    pub answer: Option<Value>,
}
#[derive(Debug, Clone)]
pub struct StoredEvent {
    pub seq: u64,
    pub kind: String,
    pub pid: Option<i64>,
    pub instance_id: String,
    pub task_id: String,
    pub request_id: String,
    pub data: Value,
}
#[derive(Debug, Default)]
pub struct SessionTable {
    pub sessions: BTreeMap<String, Session>,
    pub questions: BTreeMap<String, Question>,
    pub events: Vec<StoredEvent>,
    pub seq: u64,
}
impl SessionTable {
    pub fn publish(&mut self, kind: &str, instance_id: &str, pid: Option<i64>, data: Value) -> u64 {
        self.seq += 1;
        self.events.push(StoredEvent {
            seq: self.seq,
            kind: kind.into(),
            pid,
            instance_id: instance_id.into(),
            task_id: String::new(),
            request_id: String::new(),
            data,
        });
        if self.events.len() > 256 {
            let drop_count = self.events.len() - 256;
            self.events.drain(0..drop_count);
        }
        self.seq
    }
    pub(crate) fn prompt_expired(&mut self, instance_id: &str, pid: i64, name: &str, until: &str) {
        self.publish(
            "memory.expired",
            instance_id,
            Some(pid),
            json!({"name":name,"until":until}),
        );
    }
    pub fn publish_context(
        &mut self,
        kind: &str,
        instance_id: &str,
        pid: Option<i64>,
        task_id: &str,
        request_id: &str,
        data: Value,
    ) -> u64 {
        let seq = self.publish(kind, instance_id, pid, data);
        if let Some(event) = self.events.last_mut() {
            event.task_id = task_id.into();
            event.request_id = request_id.into();
        }
        seq
    }
    pub fn advance_cursor(&mut self, connection_id: &str, file: &str) {
        if let Some(session) = self.sessions.get_mut(connection_id) {
            session.cursor += 1;
            session.last_file = file.into();
        }
    }
    pub fn since(&self, seq: u64, visible: impl Fn(&StoredEvent) -> bool) -> ResultEvents {
        if seq > 0 && !self.events.iter().any(|event| event.seq <= seq) && self.seq > seq + 256 {
            return ResultEvents::NeedSnapshot;
        }
        if seq > self.seq
            || self
                .events
                .first()
                .is_some_and(|event| event.seq > seq.saturating_add(1))
        {
            return ResultEvents::NeedSnapshot;
        }
        ResultEvents::Events(
            self.events
                .iter()
                .filter(|event| event.seq > seq && visible(event))
                .map(|event| {
                    json!({"seq": event.seq, "kind": event.kind, "pid": event.pid,"request_id":event.request_id,"instance_id":event.instance_id,"task_id":event.task_id, "data": event.data})
                })
                .collect(),
        )
    }
    pub fn ask(&mut self, instance_id: &str, prompt: Value) -> String {
        let id = format!("q-{}", self.seq + 1);
        self.questions.insert(
            id.clone(),
            Question {
                id: id.clone(),
                instance_id: instance_id.into(),
                prompt,
                answer: None,
            },
        );
        id
    }
    pub fn answer(
        &mut self,
        id: &str,
        instance_id: &str,
        value: Value,
    ) -> Result<(), &'static str> {
        let Some(question) = self.questions.get_mut(id) else {
            return Err("The question is not in this session");
        };
        if question.instance_id != instance_id && !instance_id.is_empty() {
            return Err("The question belongs to another session");
        }
        if question.answer.is_some() {
            return Err("This question already has an answer");
        }
        question.answer = Some(value);
        Ok(())
    }
    pub fn open_session(&mut self, identity: &Identity) {
        self.sessions.insert(
            identity.connection_id.clone(),
            Session {
                id: identity.connection_id.clone(),
                role: identity.role.clone(),
                instance_id: identity.instance_id.clone(),
                pid: identity.pid,
                generation: identity.generation,
                cursor: 0,
                last_file: String::new(),
            },
        );
    }
    pub fn close_session(&mut self, connection_id: &str) {
        self.sessions.remove(connection_id);
    }
    pub fn identity_of(&self, epoch: &str, connection_id: &str) -> crate::Result<Identity> {
        let session = self
            .sessions
            .get(connection_id)
            .ok_or_else(|| KernelError::permission("The connection closed"))?;
        Ok(Identity {
            connection_id: session.id.clone(),
            role: session.role.clone(),
            instance_id: session.instance_id.clone(),
            pid: session.pid,
            generation: session.generation,
            epoch: epoch.into(),
        })
    }
    pub fn visible_questions(&self, role: &str, instance_id: &str) -> Vec<Value> {
        self.questions
            .values()
            .filter(|question| {
                question.answer.is_none()
                    && (role == "admin" || question.instance_id == instance_id)
            })
            .map(|question| json!({"id": question.id, "prompt": question.prompt}))
            .collect()
    }
    pub fn visible_answer(&self, id: &str, role: &str, instance_id: &str) -> Option<Option<Value>> {
        self.questions
            .get(id)
            .filter(|question| role == "admin" || question.instance_id == instance_id)
            .map(|question| question.answer.clone())
    }
}
pub enum ResultEvents {
    NeedSnapshot,
    Events(Vec<Value>),
}
