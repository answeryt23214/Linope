pub(crate) struct Ask {
    pub pid: String,
    pub body: String,
}

pub(crate) fn parse(pid: &str, body: &[&str]) -> Ask {
    Ask {
        pid: pid.to_owned(),
        body: body.join(" "),
    }
}
