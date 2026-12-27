use super::link::Link;
use crate::{KernelError, Result};
use url::Url;
pub fn resource_uri(link: &Link, base: &str) -> Result<String> {
    if link.handle.is_empty() {
        return Err(KernelError::value("a resource URI requires a link handle"));
    }
    let mut url = Url::parse(base.trim_end_matches('/'))
        .map_err(|_| KernelError::value("resource base URL must use HTTP or HTTPS"))?;
    if !["http", "https"].contains(&url.scheme()) || url.host_str().is_none() {
        return Err(KernelError::value(
            "resource base URL must use HTTP or HTTPS",
        ));
    }
    url.path_segments_mut()
        .map_err(|_| KernelError::value("resource base URL must use HTTP or HTTPS"))?
        .pop_if_empty()
        .push("resources")
        .push(&link.handle);
    Ok(url.into())
}
pub fn content_uri(link: &Link, base: &str) -> Result<String> {
    Ok(resource_uri(link, base)? + "/content")
}
pub fn action_uri(link: &Link, base: &str) -> Result<String> {
    if !["pin", "swap", "admit"].contains(&link.relation.as_str()) {
        return Err(KernelError::value(
            "resource action must be pin, swap, or admit",
        ));
    }
    Ok(resource_uri(link, base)? + "/" + &link.relation)
}
fn local(value: &str) -> Result<Vec<String>> {
    let url =
        Url::parse(value).map_err(|_| KernelError::value("resource URI must use HTTP or HTTPS"))?;
    if !["http", "https"].contains(&url.scheme()) {
        return Err(KernelError::value("resource URI must use HTTP or HTTPS"));
    }
    if ![
        Some("127.0.0.1"),
        Some("localhost"),
        Some("[::1]"),
        Some("::1"),
    ]
    .contains(&url.host_str())
    {
        return Err(KernelError::value(
            "resource URI must target the local Linope server",
        ));
    }
    if url.query().is_some() || url.fragment().is_some() {
        return Err(KernelError::value(
            "resource URI cannot contain a query or fragment",
        ));
    }
    Ok(url
        .path()
        .split('/')
        .filter(|p| !p.is_empty())
        .map(decode)
        .collect())
}
fn decode(text: &str) -> String {
    let mut bytes = Vec::new();
    let raw = text.as_bytes();
    let mut i = 0;
    while i < raw.len() {
        if raw[i] == b'%'
            && i + 2 < raw.len()
            && let Ok(byte) = u8::from_str_radix(&text[i + 1..i + 3], 16)
        {
            bytes.push(byte);
            i += 3;
            continue;
        }
        bytes.push(raw[i]);
        i += 1;
    }
    String::from_utf8_lossy(&bytes).into()
}
fn handle(value: &str) -> Result<String> {
    if value.is_empty() || !value.bytes().all(|b| b.is_ascii_hexdigit()) {
        Err(KernelError::value(
            "resource URI contains an invalid opaque id",
        ))
    } else {
        Ok(value.into())
    }
}
pub fn parse_resource_uri(value: &str) -> Result<String> {
    let p = local(value)?;
    if p.len() != 2 || p[0] != "resources" {
        return Err(KernelError::value(
            "resource URI must have the form /resources/<id>",
        ));
    }
    handle(&p[1])
}
pub fn parse_content_uri(value: &str) -> Result<String> {
    let p = local(value)?;
    if p.len() != 3 || p[0] != "resources" || p[2] != "content" {
        return Err(KernelError::value(
            "content URI must have the form /resources/<id>/content",
        ));
    }
    handle(&p[1])
}
pub fn parse_action_uri(value: &str) -> Result<(String, String)> {
    let p = local(value)?;
    if p.len() != 3 || p[0] != "resources" {
        return Err(KernelError::value(
            "action URI must have the form /resources/<id>/<action>",
        ));
    }
    if !["pin", "swap", "admit"].contains(&p[2].as_str()) {
        return Err(KernelError::value(
            "resource action must be pin, swap, or admit",
        ));
    }
    Ok((handle(&p[1])?, p[2].clone()))
}
