//! File-mailbox polling, hello acceptance, and session replies.
use crate::runtime::KernelRuntime;
use crate::{
    Result,
    communication::identity::{self, Identity},
    file_system::{
        mailbox::{self, Polled},
        message::{FileMessage, PROTOCOL},
    },
    thread::ThreadTable,
};
use serde_json::{Value, json};

impl KernelRuntime {
    pub fn hello(&mut self, message: &FileMessage) -> Result<Identity> {
        let credential = message.params["credential"].as_str().unwrap_or("");
        let identity = identity::authenticate(
            &self.epoch,
            &self.admin_token,
            &mut self.credentials,
            identity::HelloClaim {
                method: message.method.as_deref(),
                protocol: message.params["protocol"].as_u64().unwrap_or(0),
                role: message.params["role"].as_str().unwrap_or(""),
                credential,
                expected_protocol: PROTOCOL,
            },
        )?;
        self.sessions.open_session(&identity);
        let _ = std::fs::remove_file(mailbox::boot_path(&self.fs_root, &self.epoch, credential));
        if let Some(instance) = self.instances.get_mut(&identity.instance_id) {
            instance.connection_id = identity.connection_id.clone();
            instance.ready = !self.children.contains_key(&identity.instance_id);
        }
        self.sessions.publish(
            "ready",
            &identity.instance_id,
            Some(identity.pid).filter(|pid| *pid > 0),
            json!({"role": identity.role}),
        );
        let session = json!({
            "connection_id": identity.connection_id,
            "role": identity.role,
            "instance_id": identity.instance_id,
            "pid": identity.pid,
            "epoch": identity.epoch,
        });
        let path = mailbox::records_dir(&self.fs_root)
            .parent()
            .unwrap_or(&self.fs_root)
            .join("sessions")
            .join(format!("{}.json", identity.connection_id));
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(path, session.to_string());
        Ok(identity)
    }

    pub fn issue_credential(&mut self, identity: Identity) -> String {
        identity::issue(&mut self.credentials, identity)
    }

    pub fn pump(&mut self) -> Result<bool> {
        let mut active = false;
        let ingress = mailbox::ingress_dir(&self.fs_root, &self.epoch);
        for item in mailbox::poll(&ingress)? {
            active = true;
            match item {
                Polled::Damaged(_, message) => {
                    self.sessions
                        .publish("protocol.error", "", None, json!({"message": message}));
                }
                Polled::Message(name, message) => {
                    if let Err(error) = self.accept_hello(&message) {
                        self.reply_client(&message, Err(error))?;
                    }
                    mailbox::consume(&ingress, &name)?;
                }
            }
        }
        let ids: Vec<String> = self.sessions.sessions.keys().cloned().collect();
        for id in ids {
            let dir = mailbox::session_dir(&self.fs_root, &self.epoch, &id, true);
            let mut items = mailbox::poll(&dir)?;
            items.sort_by_key(|item| match item {
                Polled::Message(_, message)
                    if message.method.as_deref() == Some("process.progress")
                        && (message.params["notice"]["kind"] == "diagnostic"
                            || message.params.get("batch").is_some()) =>
                {
                    2
                }
                Polled::Message(_, message) if message.is_control() || message.method.is_none() => {
                    0
                }
                _ => 1,
            });
            for item in items.into_iter().take(16) {
                active = true;
                match item {
                    Polled::Damaged(name, message) => {
                        self.sessions.publish(
                            "protocol.error",
                            "",
                            None,
                            json!({"message": message}),
                        );
                        mailbox::consume(&dir, &name)?;
                    }
                    Polled::Message(name, message) => {
                        self.sessions.advance_cursor(&id, &name);
                        self.handle_session(&id, &message)?;
                        mailbox::consume(&dir, &name)?;
                        if !self.sessions.sessions.contains_key(&id) {
                            break;
                        }
                    }
                }
            }
            let inbox = mailbox::diagnostic_inbox(&self.fs_root, &self.epoch, &id);
            for item in mailbox::poll(&inbox)?.into_iter().take(8) {
                if let Polled::Message(name, message) = item {
                    let identity = self.sessions.identity_of(&self.epoch, &id)?;
                    let _ = self.progress(&identity, &message.params);
                    mailbox::consume(&inbox, &name)?;
                }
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

    fn accept_hello(&mut self, message: &FileMessage) -> Result<()> {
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
        std::fs::create_dir_all(mailbox::session_dir(
            &self.fs_root,
            &self.epoch,
            &identity.connection_id,
            true,
        ))?;
        std::fs::create_dir_all(mailbox::session_dir(
            &self.fs_root,
            &self.epoch,
            &identity.connection_id,
            false,
        ))?;
        let result = json!({
            "protocol": PROTOCOL,
            "kernel_epoch": identity.epoch,
            "connection_id": identity.connection_id,
            "instance_id": identity.instance_id,
            "pid": identity.pid,
            "generation": identity.generation,
            "task_id": task_id,
        });
        self.reply_client(message, Ok(result))
    }

    fn reply_client(&self, message: &FileMessage, result: Result<Value>) -> Result<()> {
        let client_key = message.params["client_key"].as_str().unwrap_or("");
        if client_key.is_empty() {
            return Ok(());
        }
        let reply = match result {
            Ok(value) => FileMessage::success(message.id.clone(), value),
            Err(error) => FileMessage::failure(message.id.clone(), -32000, error.message),
        };
        mailbox::post(
            &mailbox::replies_dir(&self.fs_root, &self.epoch, client_key),
            &reply,
        )?;
        Ok(())
    }

    fn handle_session(&mut self, connection_id: &str, message: &FileMessage) -> Result<()> {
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
            let mut incoming = message.clone();
            incoming.request_id = id.to_owned();
            incoming.task_id = job.target.task_id.clone();
            if self.persist_context(&identity, &mut incoming).is_err() {
                return self.finish_inflight(
                    id,
                    &FileMessage::failure(
                        message.id.clone(),
                        -32000,
                        "The context commit is pending and was not delivered",
                    ),
                );
            }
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
            } else if identity.role == "admin" && mailbox::safe_key(id) == id {
                incoming.request_id = id.into();
            }
        }
        let record = incoming.enters_context();
        self.defer_reply = false;
        let result = if record && self.persist_context(&identity, &mut incoming).is_err() {
            Err(crate::KernelError::runtime(
                "The context commit is pending and was not delivered",
            ))
        } else {
            self.dispatch(&identity, &incoming)
        };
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
            && self.persist_context(&identity, &mut reply).is_err()
        {
            reply = FileMessage::failure(
                message.id.clone(),
                -32000,
                "The context commit is pending and was not delivered",
            );
        }
        mailbox::post(
            &mailbox::session_dir(&self.fs_root, &self.epoch, connection_id, false),
            &reply,
        )?;
        Ok(())
    }
}
