use hmac::{Hmac, Mac};
use rand::RngCore;
use sha2::Sha256;
use std::sync::OnceLock;
static KEY: OnceLock<[u8; 32]> = OnceLock::new();
pub fn opaque(parts: &[&str]) -> String {
    let key = KEY.get_or_init(|| {
        let mut key = [0; 32];
        rand::rngs::OsRng.fill_bytes(&mut key);
        key
    });
    let mut mac = Hmac::<Sha256>::new_from_slice(key).unwrap();
    mac.update(parts.join("\u{1f}").as_bytes());
    mac.finalize()
        .into_bytes()
        .iter()
        .take(16)
        .map(|b| format!("{b:02x}"))
        .collect()
}
