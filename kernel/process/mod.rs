pub mod declaration;
pub mod instance;
pub mod ledger;
pub(crate) mod pid;
pub mod process_creat;
pub mod process_manager;
pub mod profile;
pub mod reconcile;
pub mod resource_record;

#[cfg(test)]
#[path = "tests/test_native_resources.rs"]
mod tests;

#[cfg(test)]
#[path = "tests/test_native_records.rs"]
mod record_tests;

#[cfg(test)]
#[path = "tests/test_process_connection.rs"]
mod connection_tests;
