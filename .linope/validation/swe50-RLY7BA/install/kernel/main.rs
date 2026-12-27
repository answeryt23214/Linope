//! Native client. Only lifecycle operations run outside command.execute.
use linope_kernel::{
    Result, environment::mount, process::process_creat::instances::repo_root, runtime::host,
};
use std::path::PathBuf;

fn flag(args: &[String], name: &str) -> Option<PathBuf> {
    args.windows(2)
        .find(|pair| pair[0] == name)
        .map(|pair| PathBuf::from(&pair[1]))
}

fn run(args: &[String]) -> Result<()> {
    let command = args.first().map(String::as_str);
    let lifecycle = matches!(command, Some("serve" | "status" | "stop"));
    // A --workspace in a message body must never change the destination.
    let path = lifecycle
        .then(|| flag(args, "--workspace"))
        .flatten()
        .or_else(|| std::env::var_os("LINOPE_WORKSPACE").map(PathBuf::from))
        .unwrap_or(std::env::current_dir()?);
    let workspace = mount::canonical(&path)?;
    let value = match command {
        Some("serve") => {
            let install = match flag(args, "--install") {
                Some(path) => mount::canonical(&path)?,
                None => repo_root()?,
            };
            return host::serve(workspace, install);
        }
        Some("status") => host::status(&workspace)?,
        Some("stop") => host::stop(&workspace)?,
        _ => host::execute(&workspace, args)?,
    };
    println!("{value}");
    Ok(())
}
fn main() {
    if let Err(error) = run(&std::env::args().skip(1).collect::<Vec<_>>()) {
        eprintln!("{error}");
        std::process::exit(2);
    }
}
