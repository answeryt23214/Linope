use super::link::Link;
use crate::Object;
#[derive(Debug, Clone)]
pub struct Representation {
    pub facts: Object,
    pub links: Vec<Link>,
}
