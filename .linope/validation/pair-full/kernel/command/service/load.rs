use crate::{Result, command::process::listen::parse_pid};

pub(crate) struct Load {
    pub id: i64,
    pub body: String,
}

pub(crate) fn parse(id: &str, body: &[&str]) -> Result<Load> {
    Ok(Load {
        id: parse_pid(id)?,
        body: body.join(" "),
    })
}
