# Web search

The static TypeScript modules preserve the provider/tool names and `{query, limit}` schema. `limit` is 1–10, default 5. Successful results are `{success:true,data:{web:[{title,url,description,position}]}}`.

DuckDuckGo (`ddgs`) uses Node HTTP and HTML parsing; no ddgs package or Python runtime is required. Brave, DeepSeek, Exa, Firecrawl, Keenable, Parallel, SearXNG and Tavily retain their request/result mappings. Credentials or the SearXNG URL come from explicit `context.secrets`. Empty/oversized queries and HTTP failures return explicit errors.

Tests use local HTTP/HTML replacements; no claim is made that a paid provider or live search endpoint was exercised. See [capability API](../../../README.md).
