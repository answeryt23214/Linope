pub mod declaration;
pub mod ledger;
pub mod process_creat;
pub mod process_manager;
pub mod process_runtime;
pub mod profile;
pub mod reconcile;
pub mod resource_record;

#[cfg(test)]
#[path = "tests/test_native_resources.rs"]
mod tests;

#[cfg(test)]
#[path = "tests/test_native_records.rs"]
mod record_tests;
