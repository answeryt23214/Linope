export type Operations = Record<string, unknown>;
/** Static business function exports replace source-language introspection. */
export declare function invoke(operations: Operations, kind: string, body: unknown): Promise<unknown>;
