import { object } from "../../types.js";
export function read_usage(raw) {
    if (!raw || typeof raw !== "object")
        return undefined;
    const row = object(raw), found = {};
    for (const [target, names] of [
        [
            "input",
            [
                "input",
                "input_tokens",
                "prompt_tokens",
                "prompt_token_count",
                "promptTokenCount",
            ],
        ],
        [
            "output",
            [
                "output",
                "output_tokens",
                "completion_tokens",
                "candidates_token_count",
                "candidatesTokenCount",
            ],
        ],
    ]) {
        for (const key of names) {
            if (typeof row[key] === "number" && Number.isInteger(row[key])) {
                found[target] = row[key];
                break;
            }
        }
    }
    return Object.keys(found).length ? found : undefined;
}
export function usage_part(usage) {
    return usage ? { type: "usage", usage } : undefined;
}
