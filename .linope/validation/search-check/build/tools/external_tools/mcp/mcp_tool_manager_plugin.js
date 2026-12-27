import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { privateConfig } from "../../../lp.js";
import { object, } from "../../../types.js";
export async function hub_url() {
    const url = privateConfig("tools.mcp_tool_manager").url;
    if (typeof url !== "string" || !url)
        throw new Error("MCP default URL is missing from the plugin package");
    return url;
}
export async function discover_tools(params = {}, context = {}) {
    const payload = JSON.parse(await load("tool", { name: "list" }, params, context));
    if (!payload.tools?.length)
        throw new Error("MCPHub returned no tools");
    return payload.tools;
}
export function content_text(result) {
    const content = Array.isArray(result.content) ? result.content : [];
    const parts = content
        .filter((p) => p && typeof p === "object" && p.text)
        .map((p) => String(p.text));
    return parts.length
        ? parts.join("\n")
        : result.structuredContent != null
            ? JSON.stringify(result.structuredContent)
            : "";
}
export async function load(kind, body, params = {}, context = {}) {
    if (kind !== "tool")
        throw new Error(`Unsupported resource kind: ${kind}`);
    const args = typeof body === "string" ? { name: body } : object(body ?? {}), name = String(args.name || ""), arguments_ = object(args.arguments || {}), url = String(params.url || (await hub_url()));
    const client = new Client({ name: "linope-capability", version: "0.1.2" }), transport = new StreamableHTTPClientTransport(new URL(url));
    try {
        await client.connect(transport);
        if (!name || name === "list") {
            const tools = [];
            let cursor;
            do {
                context.signal?.throwIfAborted();
                const page = await client.listTools(cursor ? { cursor } : undefined, {
                    signal: context.signal,
                    timeout: 30000,
                });
                tools.push(...page.tools.map((t) => ({
                    name: t.name,
                    description: t.description || "",
                    parameters: t.inputSchema,
                })));
                cursor = page.nextCursor;
            } while (cursor);
            return JSON.stringify({ success: true, tools });
        }
        const result = await client.callTool({ name, arguments: arguments_ }, undefined, { signal: context.signal, timeout: 300000 }), text = content_text(result);
        if (result.isError)
            throw new Error(text || `MCP tool failed: ${name}`);
        return text;
    }
    catch (error) {
        if (error instanceof TypeError && error.message.includes("fetch"))
            throw new Error(`MCPHub is not running at ${url}`, { cause: error });
        throw error;
    }
    finally {
        await client.close();
    }
}
export const PLUGIN_NAME = "mcp_tool_manager";
export const PLUGIN_VERSION = "1.0";
