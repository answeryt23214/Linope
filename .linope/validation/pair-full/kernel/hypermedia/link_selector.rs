use super::{link::Link, representation::Representation};
pub struct FollowResult {
    pub followed: Vec<Link>,
    pub left: Vec<Link>,
}
pub fn select_links(page: &Representation, selected: &[String]) -> FollowResult {
    let (followed, left) = page
        .links
        .iter()
        .cloned()
        .partition(|link| selected.contains(&link.resource_id) && link.can_follow());
    FollowResult { followed, left }
}
pub fn link_named<'a>(page: &'a Representation, relation: &str) -> Option<&'a Link> {
    page.links
        .iter()
        .find(|link| link.relation == relation && link.can_follow())
}
