export function find_turn_pair_end(messages, user_index) {
    let index = user_index + 1;
    if (index >= messages.length || messages[index].role !== "assistant")
        return index;
    index++;
    while (index < messages.length && messages[index].role === "tool")
        index++;
    return index;
}
