pub mod file;
pub mod grammar;
pub mod log;
pub mod memory;
pub mod model;
pub mod process;
pub mod resource;
pub mod service;

#[cfg(test)]
#[path = "tests/test_contracts.rs"]
mod tests;

#[cfg(test)]
#[path = "tests/test_native_parser.rs"]
mod parser_tests;

#[cfg(test)]
#[path = "tests/test_dispatch_baseline.rs"]
mod dispatch_baseline;
