use crate::{
    Result,
    command::grammar::parser::{Invocation, parse, usage},
};

pub(crate) fn parse_use(tail: &[String]) -> Result<Invocation> {
    let parsed = parse(tail, &[("change", "repeat")])?;
    if parsed.position.len() != 1 || parsed.body.is_some() {
        return Err(usage("usage: model use <card>"));
    }
    Ok(parsed)
}
