export class DependencyUnavailable extends Error {
    code = "DEPENDENCY_UNAVAILABLE";
    constructor(name) {
        super(`Required capability dependency is unavailable: ${name}`);
        this.name = "DependencyUnavailable";
    }
}
export function object(value) {
    if (!value || typeof value !== "object" || Array.isArray(value))
        throw new TypeError("Expected an object");
    return value;
}
export function errorText(error) {
    return error instanceof Error ? error.message : String(error);
}
export function ok(fields) {
    return JSON.stringify({ success: true, ...fields });
}
export function failure(error) {
    return JSON.stringify({ success: false, error: errorText(error) });
}
