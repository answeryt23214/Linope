//! Connection identity and one-time startup credentials.
use crate::{KernelError, Result, resource::lease::random_hex};
use std::collections::BTreeMap;

#[derive(Clone)]
pub struct Identity {
    pub connection_id: String,
    pub role: String,
    pub instance_id: String,
    pub pid: i64,
    pub generation: u64,
    pub epoch: String,
}

pub struct HelloClaim<'a> {
    pub method: Option<&'a str>,
    pub protocol: u64,
    pub role: &'a str,
    pub credential: &'a str,
    pub expected_protocol: u64,
}

pub fn authenticate(
    epoch: &str,
    admin_token: &str,
    credentials: &mut BTreeMap<String, Identity>,
    claim: HelloClaim<'_>,
) -> Result<Identity> {
    if claim.method != Some("hello") {
        return Err(KernelError::permission("The first message must be hello"));
    }
    if claim.protocol != claim.expected_protocol {
        return Err(KernelError::value("Unsupported protocol version"));
    }
    let identity = match claim.role {
        "admin" if claim.credential == admin_token => Identity {
            connection_id: random_hex(8),
            role: "admin".into(),
            instance_id: "kernel".into(),
            pid: 0,
            generation: 0,
            epoch: epoch.into(),
        },
        "capability" | "plugin" => {
            let pending = credentials
                .remove(claim.credential)
                .ok_or_else(|| KernelError::permission("The startup credential is not valid"))?;
            if pending.role != claim.role || pending.epoch != epoch {
                return Err(KernelError::permission(
                    "The startup credential is not valid",
                ));
            }
            pending
        }
        _ => return Err(KernelError::permission("The connection role is not valid")),
    };
    let mut identity = identity;
    if identity.connection_id.is_empty() {
        identity.connection_id = random_hex(8);
    }
    Ok(identity)
}

pub fn issue(credentials: &mut BTreeMap<String, Identity>, identity: Identity) -> String {
    let token = random_hex(24);
    credentials.insert(token.clone(), identity);
    token
}
