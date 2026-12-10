pub mod convention;
pub mod dispatch;
pub mod events;
pub mod file;
pub mod log;
pub mod memory;
pub mod model;
pub mod parser;
pub mod process;
pub mod runtime;
pub mod screen;
pub mod server;
pub mod service;

#[cfg(test)]
#[path = "tests/test_contracts.rs"]
mod tests;

#[cfg(test)]
#[path = "tests/test_native_parser.rs"]
mod parser_tests;
