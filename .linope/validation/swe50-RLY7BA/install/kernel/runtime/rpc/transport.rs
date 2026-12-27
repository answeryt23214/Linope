//! Authenticate the connection once, then bind every frame to that session.
use crate::runtime::KernelRuntime;
use crate::{
    Result,
    communication::identity::{self, Identity},
    file_system::{
        message::{FileMessage, PROTOCOL},
        paths,
    },
    thread::ThreadTable,
};
use serde_json::{Value, json};

impl KernelRuntime {
    pub fn hello(&mut self, message: &FileMessage) -> Result<Identity> {
        let credential = message.params["credential"].as_str().unwrap_or("");
        let identity = identity::authenticate(
            &self.epoch,
            &self.transport.admin_proof(),
            &mut self.credentials,
            identity::HelloClaim {
                method: message.method.as_deref(),
                protocol: message.params["protocol"].as_u64().unwrap_or(0),
                role: message.params["role"].as_str().unwrap_or(""),
                credential,
                expected_protocol: PROTOCOL,
            },
        )?;
        if let Some(instance) = self.instances.get_mut(&identity.instance_id) {
            if instance.generation != identity.generation || instance.pid != identity.pid {
                return Err(crate::KernelError::permission("Stale process identity"));
            }
            if identity.role == "capability" {
                instance.connection_id = identity.connection_id.clone();
                instance.ready = !self.children.contains_key(&identity.instance_id);
            }
        }
        self.sessions.open_session(&identity);
        #[cfg(test)]
        self.transport.attach_test(&identity.connection_id);
        self.sessions.publish(
            "ready",
            &identity.instance_id,
            Some(identity.pid).filter(|pid| *pid > 0),
            json!({"role": identity.role}),
        );
        self.refresh_resource_access();
        Ok(identity)
    }

    pub fn issue_credential(&mut self, identity: Identity) -> String {
        identity::issue(&mut self.credentials, identity)
    }

    pub fn pump(&mut self) -> Result<bool> {
        let mut active = false;
        use crate::runtime::host::transport::Event;
        self.transport.accept();
        for _ in 0..64 {
            let Some(event) = self.transport.next() else {
                break;
            };
            active = true;
            match event {
                Event::Open(message, peer, bound) => match self.accept_hello(&message) {
                    Ok(result) => {
                        let id = result["connection_id"].as_str().unwrap().to_owned();
                        if peer.post(FileMessage::success(message.id, result)).is_ok()
                            && bound.send(id.clone()).is_ok()
                        {
                            self.transport.peers.insert(id, peer);
                        } else {
                            self.close_connection(&id)?;
                        }
                    }
                    Err(e) => {
                        let _ = peer.post(FileMessage::failure(message.id, -32000, e.message));
                    }
                },
                Event::Message(id, msg) => {
                    if self.sessions.sessions.contains_key(&id)
                        && let Err(error) = self.handle_session(&id, &msg)
                    {
                        self.note_diagnostic(
                            "warn",
                            "kernel",
                            "session.error",
                            json!({"error":error.message}),
                        );
                        self.close_connection(&id)?;
                    }
                }
                Event::Closed(id) => self.close_connection(&id)?,
            }
        }
        self.drain_all_plugin_io();
        if let Some(log) = &self.diagnostics {
            let _ = log.flush();
        }
        self.advance_jobs()?;
        self.drain_model_calls()?;
        self.drain_archives()?;
        Ok(active)
    }

    fn close_connection(&mut self, id: &str) -> Result<()> {
        self.transport.peers.remove(id);
        if let Some(s) = self.sessions.sessions.remove(id)
            && s.role == "capability"
            && self
                .instances
                .get(&s.instance_id)
                .is_some_and(|p| p.connection_id == id)
        {
            self.stop(&self.administrator(), &json!({"instance_id":s.instance_id}))?;
        }
        self.refresh_resource_access();
        Ok(())
    }
    pub(crate) fn accept_hello(&mut self, message: &FileMessage) -> Result<Value> {
        let identity = self.hello(message)?;
        if identity.pid > 0 {
            self.tasks
                .entry(identity.pid)
                .or_insert_with(|| ThreadTable::with_sink(identity.pid, self.event_sink.clone()));
        }
        let task_id = if identity.pid > 0 {
            identity.pid.to_string()
        } else {
            String::new()
        };
        let mut result = json!({
            "protocol": PROTOCOL,
            "kernel_epoch": identity.epoch,
            "connection_id": identity.connection_id,
            "instance_id": identity.instance_id,
            "pid": identity.pid,
            "generation": identity.generation,
            "task_id": task_id,
        });
        if identity.role == "admin" {
            result["workspace"] = json!(self.workspace);
        }
        Ok(result)
    }

    pub(crate) fn handle_session(
        &mut self,
        connection_id: &str,
        message: &FileMessage,
    ) -> Result<()> {
        if !message.kernel_epoch.is_empty() && message.kernel_epoch != self.epoch {
            return Ok(());
        }
        if message.method.is_none() && self.accept_review(connection_id, message)? {
            return Ok(());
        }
        if message.method.is_none()
            && let Some(id) = message.id.as_ref().and_then(Value::as_str)
            && let Some(job) = self.broker.inflight.get(id)
            && self
                .instances
                .get(&job.target_instance)
                .is_some_and(|instance| instance.connection_id == connection_id)
        {
            let identity = self.sessions.identity_of(&self.epoch, connection_id)?;
            if self.broker.is_cancelled(id)
                || self.broker.is_cancelled(&job.parent_request_id)
                || self.expired(id)
            {
                return self.finish_inflight(
                    id,
                    &FileMessage::failure(message.id.clone(), -32000, "Cancelled"),
                );
            }
            let mut incoming = message.clone();
            incoming.request_id = id.to_owned();
            incoming.task_id = job.target.task_id.clone();
            self.persist_context(&identity, &mut incoming);
            return self.finish_inflight(id, &incoming);
        }
        let identity = self.sessions.identity_of(&self.epoch, connection_id)?;
        let mut incoming = message.clone();
        if message.method.is_none() {
            return Ok(());
        }
        if let Some(id) = incoming.params["request_id"].as_str() {
            if let Some(job) = self
                .broker
                .inflight
                .get(id)
                .filter(|j| j.target_instance == identity.instance_id)
            {
                incoming.task_id = job.target.task_id.clone();
                incoming.request_id = id.into();
            } else if identity.role == "admin" && paths::safe_key(id) == id {
                incoming.request_id = id.into();
            }
        }
        let record = incoming.enters_context();
        self.defer_reply = false;
        if record {
            self.persist_context(&identity, &mut incoming);
        }
        let result = self.dispatch(&identity, &incoming);
        let mut reply = match result {
            Ok(result) => FileMessage::success(message.id.clone(), result),
            Err(error) => {
                let mut failure =
                    FileMessage::failure(message.id.clone(), -32000, error.message.clone());
                if let Some(detail) = failure.error.as_mut() {
                    detail.data = Some(self.update_page(&error.message));
                }
                failure
            }
        };
        if self.defer_reply || message.id.is_none() {
            return Ok(());
        }
        reply.stamp(
            &self.epoch,
            Some(identity.pid).filter(|pid| *pid > 0),
            &identity.instance_id,
            &incoming.task_id,
            &incoming.request_id,
        );
        reply.depends_on = incoming.depends_on.clone();
        if let Some(producer) = incoming.producer.clone() {
            reply.depends_on.push(producer);
        }
        self.isolate_result(&mut reply);
        // Neither control responses nor secret values belong to conversation history.
        if record
            && !(message.method.as_deref() == Some("resource.operate")
                && message.params["operation"] == "resolve")
        {
            self.persist_context(&identity, &mut reply);
        }
        self.transport.post(connection_id, reply)
    }
}
