use crate::{Result, command::grammar::parser::usage};

pub(crate) fn parse(count: &str) -> Result<usize> {
    count.parse().map_err(|_| usage("Invalid core count"))
}
