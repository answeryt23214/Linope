use crate::{
    Result,
    command::grammar::parser::{self, usage},
};

#[derive(Debug, Default, PartialEq)]
pub(crate) struct Show {
    pub pid: String,
    pub selector: String,
    pub version: Option<u64>,
    pub lines: Option<(usize, usize)>,
    pub offset: usize,
}

pub(crate) fn parse(pid: &str, tail: &[String]) -> Result<Show> {
    let args = parser::parse(
        tail,
        &[
            ("version", "int"),
            ("start", "int"),
            ("end", "int"),
            ("offset", "int"),
        ],
    )?;
    if args.body.is_some() || !args.env_file.is_empty() || args.as_json {
        return Err(usage("Invalid process show arguments"));
    }
    let number = |key: &str| -> Result<Option<usize>> {
        serde_json::from_value(args.options[key].clone())
            .map_err(|_| usage(format!("Invalid --{key}")))
    };
    let lines = match (number("start")?, number("end")?) {
        (None, None) => None,
        (Some(start), Some(end)) if start > 0 && end >= start => Some((start, end)),
        _ => return Err(usage("Invalid line range")),
    };
    let version = match &args.options["version"] {
        serde_json::Value::Null => None,
        v => Some(
            v.as_u64()
                .filter(|&v| v > 0)
                .ok_or_else(|| usage("Invalid --version"))?,
        ),
    };
    Ok(Show {
        pid: pid.to_owned(),
        selector: args.position.join(" "),
        version,
        lines,
        offset: number("offset")?.unwrap_or_default(),
    })
}
