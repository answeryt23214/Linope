use crate::{KernelError, Result, resource::pool::ResourcePool};
use serde_json::{Value, json};
pub trait Channel {
    fn send(&mut self, to: &str, message: Value, sender: &str) -> Result<String>;
    fn receive(&mut self, me: &str, after: u64) -> Result<Vec<Value>>;
    fn close(&mut self) -> Result<()>;
}
pub trait ServiceChannel: Channel {
    fn publish(&mut self, topic: &str, message: Value, sender: &str) -> Result<()>;
}
pub fn deliver(
    channel: Option<&mut dyn Channel>,
    to: &str,
    message: Value,
    sender: &str,
) -> Result<String> {
    channel
        .ok_or_else(|| KernelError::value("No channel selected"))?
        .send(to, message, sender)
}
pub fn publish(
    channel: Option<&mut dyn ServiceChannel>,
    topic: &str,
    message: Value,
    sender: &str,
) -> Result<()> {
    channel
        .ok_or_else(|| KernelError::value("No channel selected"))?
        .publish(topic, message, sender)
}
pub struct MemoryChannel<'a> {
    pub pool: &'a mut ResourcePool,
}
impl Channel for MemoryChannel<'_> {
    fn send(&mut self, to: &str, message: Value, sender: &str) -> Result<String> {
        let pid = to
            .parse()
            .map_err(|_| KernelError::new("LookupError", format!("No such open process: {to}")))?;
        let sender_pid = sender
            .parse::<i64>()
            .map_err(|_| KernelError::permission("The sender is not an authenticated process"))?;
        if sender_pid != pid {
            let sender_grants = self.pool.grants_for(sender_pid)?;
            let allowed = sender_grants.iter().any(|grant| {
                grant.allows("send")
                    && grant
                        .constraints
                        .get("target")
                        .and_then(|value| value.as_i64())
                        == Some(pid)
            });
            if !allowed {
                return Err(KernelError::permission(
                    "The sender cannot use the receiver's authorization",
                ));
            }
        }
        let grants = self.pool.grants_for(sender_pid)?.to_vec();
        let grants = if sender_pid == pid {
            grants
        } else {
            self.pool.grants_for(pid)?.to_vec()
        };
        if crate::scheduler::access::memory_grant(&grants).is_none() {
            return Err(KernelError::runtime("This process has no memory"));
        }
        let content = message["content"]
            .as_str()
            .map(str::to_owned)
            .unwrap_or_else(|| crate::scheduler::access::python_spaced_json(&message["content"]));
        crate::scheduler::access::remember(
            self.pool,
            &grants,
            message["kind"].as_str().unwrap_or("other"),
            &content,
            message["state"].as_str().unwrap_or(""),
        )?;
        Ok(crate::scheduler::access::latest_seq(self.pool, &grants)?.to_string())
    }
    fn receive(&mut self, me: &str, after: u64) -> Result<Vec<Value>> {
        let pid = me.parse().map_err(|_| KernelError::value("Invalid pid"))?;
        let grants = self.pool.grants_for(pid)?.to_vec();
        let contents = crate::scheduler::access::memory_contents(self.pool, &grants, "")?
            .ok_or_else(|| KernelError::runtime("This process has no memory"))?;
        let mut rows:Vec<_>=contents["items"].as_array().into_iter().flatten().filter(|row|row["kind"]!="system"&&row["seq"].as_u64().unwrap_or(0)>after).map(|row|json!({"kind":row["kind"],"content":row["content"],"state":row["state"].as_str().unwrap_or(""),"seq":row["seq"],"address":row["address"]})).collect();
        rows.sort_by_key(|row| row["seq"].as_u64().unwrap_or(0));
        Ok(rows)
    }
    fn close(&mut self) -> Result<()> {
        Ok(())
    }
}
