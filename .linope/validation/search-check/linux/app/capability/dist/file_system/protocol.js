export const PROTOCOL = 2;
export function safeKey(raw) {
    const out = raw.replace(/[^A-Za-z0-9_-]/g, "_").slice(0, 120);
    return out || "unnamed";
}
export function request(id, method, params = {}) {
    return { jsonrpc: "2.0", id, method, params };
}
export function encode(message) {
    return JSON.stringify(message);
}
export function decode(text) {
    let message;
    try {
        message = JSON.parse(text);
    }
    catch (error) {
        throw new Error(`Damaged message: ${error instanceof Error ? error.message : String(error)}`);
    }
    if (message.jsonrpc !== "2.0")
        throw new Error("JSON-RPC version must be 2.0");
    validate(message);
    return message;
}
export function validate(message) {
    if (message.jsonrpc !== "2.0")
        throw new Error("JSON-RPC version must be 2.0");
    if (message.result !== undefined && message.error !== undefined)
        throw new Error("result and error are mutually exclusive");
    if (message.method &&
        (message.result !== undefined || message.error !== undefined))
        throw new Error("a request cannot include result or error");
    if (!message.method &&
        message.id !== undefined &&
        message.result === undefined &&
        message.error === undefined)
        throw new Error("a response needs result or error");
}
export function unwrap(value) {
    const answer = value;
    if (answer?.cancelled)
        throw new Error("Cancelled");
    if (!answer?.completed)
        throw new Error(answer?.error || "Capability did not complete");
    return answer.result;
}
