use crate::{
    Result,
    command::grammar::parser::{parse, usage},
};

pub(crate) fn parse_start(args: &[String]) -> Result<crate::command::grammar::parser::Invocation> {
    let invocation = parse(
        args,
        &[
            ("change", "repeat"),
            ("count", "int"),
            ("share", "repeat"),
            ("with", "repeat"),
            ("once", "bool"),
            ("ping", "bool"),
            ("cwd", "str"),
            ("max-runtime-seconds", "float"),
        ],
    )?;
    if invocation.position.len() != 1 || invocation.body.is_some() {
        return Err(usage("usage: process start <capability>"));
    }
    Ok(invocation)
}
