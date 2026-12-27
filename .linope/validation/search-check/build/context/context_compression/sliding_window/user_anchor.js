export function find_last_user_message_index(messages, head_end, options) {
    for (let i = messages.length - 1; i >= head_end; i--)
        if (options.is_actionable_user_turn(messages[i]) &&
            !options.is_synthetic_compression_user_turn(messages[i]))
            return i;
    return -1;
}
export function ensure_last_user_message_in_tail(messages, cut_index, head_end, options) {
    const index = find_last_user_message_index(messages, head_end, options);
    if (index < 0 || index >= cut_index)
        return cut_index;
    const adjusted = Math.max(index, head_end + 1);
    return adjusted > index
        ? Math.max(options.find_turn_pair_end(messages, index), head_end + 1)
        : adjusted;
}
