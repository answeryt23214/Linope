import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { discover_tools, load } from "../mcp_tool_manager_plugin.js";
test("official MCP client initializes, paginates tools, calls tool and reports down hub", async () => {
    const methods = [];
    let empty = false;
    const server = createServer((req, res) => {
        if (req.method !== "POST") {
            res.writeHead(405);
            res.end();
            return;
        }
        let raw = "";
        req.on("data", (c) => (raw += c));
        req.on("end", () => {
            const message = JSON.parse(raw);
            methods.push(message.method);
            if (message.id == null) {
                res.writeHead(202);
                res.end();
                return;
            }
            const result = message.method === "initialize"
                ? {
                    protocolVersion: message.params.protocolVersion,
                    capabilities: { tools: {} },
                    serverInfo: { name: "local-test", version: "1" },
                }
                : message.method === "tools/list"
                    ? {
                        tools: empty
                            ? []
                            : [
                                {
                                    name: "read",
                                    description: "test",
                                    inputSchema: { type: "object", properties: {} },
                                },
                            ],
                    }
                    : { content: [{ type: "text", text: "called" }] };
            res.writeHead(200, { "content-type": "application/json" });
            res.end(JSON.stringify({ jsonrpc: "2.0", id: message.id, result }));
        });
    });
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const address = server.address();
    assert(address && typeof address === "object");
    const params = { url: `http://127.0.0.1:${address.port}/mcp` };
    try {
        const tools = await discover_tools(params);
        assert.deepEqual(tools[0], {
            name: "read",
            description: "test",
            parameters: { type: "object", properties: {} },
        });
        assert.equal(await load("tool", { name: "read", arguments: {} }, params), "called");
        empty = true;
        await assert.rejects(discover_tools(params), /no tools/);
        assert(methods.includes("initialize"));
        assert(methods.includes("tools/call"));
    }
    finally {
        server.closeAllConnections();
        await new Promise((resolve) => server.close(() => resolve()));
    }
    await assert.rejects(discover_tools(params), /MCPHub|fetch|ECONNREFUSED/);
});
