import { test } from "node:test";
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { search, loadSearch, parseDuckDuckGo, normalize } from "../search.js";
test("search validates keys, empty and oversized queries before HTTP", async () => {
  const card = {
    provider: "deepseek",
    endpoint: "http://invalid",
    api_key_env: "KEY",
  };
  for (const query of ["", "x".repeat(129)])
    assert.equal(
      JSON.parse(await loadSearch(card, "tool", { query })).success,
      false,
    );
  await assert.rejects(search(card, { query: "hello" }), /secrets.resolve/);
});
test("DeepSeek and Keenable requests/results and HTTP failure use local replacement", async () => {
  const requests: unknown[] = [];
  const server = createServer((req, res) => {
    let data = "";
    req.on("data", (chunk) => (data += chunk));
    req.on("end", () => {
      requests.push(JSON.parse(data));
      res.setHeader("content-type", "application/json");
      if (JSON.parse(data).query === "fail") {
        res.writeHead(500);
        res.end("failure");
      } else
        res.end(
          JSON.stringify({
            results: [
              {
                title: "T",
                url: "https://example.test",
                summary: "summary",
                snippet: "snippet",
              },
            ],
          }),
        );
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const address = server.address();
    assert(address && typeof address === "object");
    for (const provider of ["deepseek", "keenable"]) {
      const card = {
          provider,
          endpoint: `http://127.0.0.1:${address.port}`,
          api_key_env: "KEY",
        },
        context = { secrets: { resolve: () => "test" } };
      const result = JSON.parse(
        await search(card, { query: "hello", limit: 3 }, context),
      );
      assert.equal(
        result.data.web[0].description,
        provider === "deepseek" ? "summary" : "snippet",
      );
      await assert.rejects(
        search(card, { query: "fail" }, context),
        /HTTP 500/,
      );
    }
    assert((requests[0] as { need_content: boolean }).need_content);
    assert((requests[2] as { disable_cards: boolean }).disable_cards);
  } finally {
    await new Promise<void>((resolve) => server.close(() => resolve()));
  }
});
test("DuckDuckGo HTML and all provider normalization retain standard result fields", () => {
  const html =
    '<div class="result"><a class="result__a" href="/l/?uddg=https%3A%2F%2Fexample.test">Title</a><span class="result__snippet">Description</span></div>';
  assert.equal(parseDuckDuckGo(html, 5)[0].url, "https://example.test");
  for (const provider of ["exa", "parallel", "tavily", "searxng"])
    assert.equal(
      normalize(
        provider,
        {
          results: [
            {
              title: "T",
              url: "https://example.test",
              content: "x",
              excerpts: ["x"],
              highlights: ["x"],
            },
          ],
        },
        5,
      )[0].description,
      "x",
    );
});
