use crate::{Result, command::grammar::parser::usage};

pub(crate) struct CreateFile {
    pub path: String,
    pub assignment: Option<(String, String)>,
}

pub(crate) fn parse(args: &[String]) -> Result<CreateFile> {
    let split = args.iter().position(|s| s == "--").unwrap_or(args.len());
    if split != 1 || args.len().saturating_sub(split + 1) > 1 {
        return Err(usage("usage: create <path> [-- name=value]"));
    }
    let assignment = if let Some(raw) = args.get(split + 1) {
        let (key, value) = raw
            .split_once('=')
            .ok_or_else(|| usage("usage: create <path> [-- name=value]"))?;
        let key = key.trim();
        if key.is_empty() || key.contains('\0') || value.contains('\0') {
            return Err(usage("Invalid assignment"));
        }
        Some((key.to_owned(), value.to_owned()))
    } else {
        None
    };
    Ok(CreateFile {
        path: args[0].clone(),
        assignment,
    })
}
