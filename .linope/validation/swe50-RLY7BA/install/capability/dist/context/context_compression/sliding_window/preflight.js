export function has_compressible_window(messages, options) {
    const start = options.align_boundary_forward(messages, options.protect_head_size(messages));
    return start < options.find_tail_cut_by_tokens(messages, start);
}
