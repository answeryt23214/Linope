pub mod serve;
pub mod stop;

pub(crate) enum ResourceAction {
    Stop,
    Serve(serve::Serve),
}

pub(crate) fn parse(args: &[String]) -> crate::Result<ResourceAction> {
    if stop::matches(args) {
        return Ok(ResourceAction::Stop);
    }
    Ok(ResourceAction::Serve(serve::parse(args)?))
}
