const CHARS_PER_TOKEN: usize = 4;

/// Match Python len(str), not UTF-8 bytes or UTF-16 code units.
pub fn estimate_tokens(text: &str) -> usize {
    text.chars().count().div_ceil(CHARS_PER_TOKEN)
}
pub(crate) const fn character_budget(tokens: usize) -> usize {
    tokens * CHARS_PER_TOKEN
}
pub fn count_texts(texts: &[&str]) -> usize {
    texts.iter().map(|text| estimate_tokens(text)).sum()
}
