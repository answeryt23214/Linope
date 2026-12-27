use super::{records::PromptFootprint, token_meter::estimate_tokens};
pub fn reserves(limit: usize) -> (usize, usize) {
    if limit == 0 {
        (0, 0)
    } else {
        ((limit / 8).max(1), (limit / 50).max(1))
    }
}
pub fn footprint(
    context_limit: usize,
    system: &str,
    message: &str,
    action: &str,
    read: &str,
) -> PromptFootprint {
    let (output_reserve, safety_margin) = reserves(context_limit);
    PromptFootprint {
        context_limit,
        system_tokens: estimate_tokens(system),
        message_tokens: estimate_tokens(message),
        action_tokens: estimate_tokens(action),
        read_tokens: estimate_tokens(read),
        output_reserve,
        safety_margin,
    }
}
pub fn context_limit_for(limit: i64) -> usize {
    if limit > 0 {
        limit as usize
    } else {
        crate::calculate::measure::FALLBACK_CONTEXT_LIMIT
    }
}
