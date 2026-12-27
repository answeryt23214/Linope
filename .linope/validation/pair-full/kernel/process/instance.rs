#[derive(Clone)]
pub struct Instance {
    pub instance_id: String,
    pub generation: u64,
    pub pid: i64,
    pub capability: String,
    pub os_identity: String,
    pub ready: bool,
    pub bootstrap: bool,
    pub connection_id: String,
    pub command: Vec<String>,
}
