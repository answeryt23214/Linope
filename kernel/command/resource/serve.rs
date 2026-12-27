use crate::{
    Result,
    command::grammar::parser::{parse as parse_flags, usage},
};

pub(crate) struct Serve {
    pub host: String,
    pub port: u16,
}

pub(crate) fn parse(args: &[String]) -> Result<Serve> {
    if args.first().map(String::as_str) != Some("serve") {
        return Err(usage("usage: resource serve [--host 127.0.0.1] [--port 0]"));
    }
    let parsed = parse_flags(&args[1..], &[("host", "str"), ("port", "int")])?;
    if !parsed.position.is_empty() || parsed.body.is_some() {
        return Err(usage("usage: resource serve"));
    }
    let port = parsed.options["port"].as_i64().unwrap_or(0);
    if !(0..=65535).contains(&port) {
        return Err(usage("Port must be in 0-65535"));
    }
    Ok(Serve {
        host: parsed.options["host"]
            .as_str()
            .unwrap_or("127.0.0.1")
            .to_owned(),
        port: port as u16,
    })
}
