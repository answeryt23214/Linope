use crate::{calculate::measure::Pressure, thread::ThreadTable};
pub fn relieve(table: &mut ThreadTable, pressure: &Pressure, delegating: bool) -> usize {
    if pressure.activity != "closed"
        && ((pressure.peers > 0 && pressure.activity == "with")
            || (delegating && ["self", "with"].contains(&pressure.activity.as_str())))
    {
        table.open(None, Default::default(), "idle");
    }
    table.threads().len()
}
