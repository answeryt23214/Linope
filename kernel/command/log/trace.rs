use crate::{Result, command::process::listen::parse_pid};

pub(crate) fn parse(pid: &str) -> Result<i64> {
    parse_pid(pid)
}
