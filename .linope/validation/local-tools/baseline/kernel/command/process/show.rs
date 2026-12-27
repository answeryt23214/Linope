pub(crate) struct Show {
    pub pid: String,
    pub selector: String,
}

pub(crate) fn parse(pid: &str, tail: &[&str]) -> Show {
    Show {
        pid: pid.to_owned(),
        selector: tail.join(" "),
    }
}
