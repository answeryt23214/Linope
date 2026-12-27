pub mod activity;
pub mod context;
pub mod journal;
pub use journal::DiagnosticLog;

#[cfg(test)]
#[path = "tests/test_native_journal.rs"]
mod tests;
