#[path = "log.rs"]
mod query;
pub mod trace;

pub(crate) use query::parse;
pub use query::{is_runtime_query, runtime_params};
