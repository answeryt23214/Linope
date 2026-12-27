//! Native kernel mechanisms. Modules mirror the existing kernel directories.
//!
//! The Python reference is pinned in Git. No Python
//! interpreter, provider implementation, or UI is linked into this library.

pub mod calculate;
pub mod command;
pub mod communication;
pub mod environment;
pub mod error;
pub mod file_system;
pub mod hypermedia;
pub mod load_balancing;
pub mod process;
pub mod resource;
pub mod runtime;
pub mod scheduler;
pub mod services;
pub mod thread;
pub mod trace;

pub use error::{KernelError, Result};
pub type Object = serde_json::Map<String, serde_json::Value>;

#[cfg(test)]
pub(crate) mod test_support;
