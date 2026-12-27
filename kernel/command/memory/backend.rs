use crate::{Result, command::grammar::parser::usage};

pub(crate) enum Backend {
    Show,
    Set { name: String, path: String },
}

pub(crate) fn parse(args: &[String]) -> Result<Backend> {
    if args.first().map(String::as_str) != Some("backend") {
        return Err(usage(
            "usage: memory backend [memory | local --path <folder>]",
        ));
    }
    if args.len() == 1 {
        return Ok(Backend::Show);
    }
    let name = &args[1];
    match name.as_str() {
        "memory" if args.len() == 2 => Ok(Backend::Set {
            name: name.clone(),
            path: String::new(),
        }),
        "local" if args.len() == 4 && args[2] == "--path" && !args[3].trim().is_empty() => {
            Ok(Backend::Set {
                name: name.clone(),
                path: args[3].clone(),
            })
        }
        _ => Err(usage(
            "usage: memory backend [memory | local --path <folder>]",
        )),
    }
}
