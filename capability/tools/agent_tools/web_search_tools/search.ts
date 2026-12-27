import { load as parseHtml } from "cheerio";
import {
  DependencyUnavailable,
  object,
  failure,
  ok,
  type JsonObject,
  type CapabilityContext,
} from "../../../types.js";
export interface SearchCard {
  endpoint: string;
  api_key_env: string;
  provider: string;
}
const rows = (value: unknown): JsonObject[] =>
  Array.isArray(value)
    ? (value.filter(
        (x) => x && typeof x === "object" && !Array.isArray(x),
      ) as JsonObject[])
    : [];
export function normalize(
  provider: string,
  payload: JsonObject,
  limit: number,
): JsonObject[] {
  if (provider === "firecrawl" && payload.success === false)
    throw new Error(String(payload.error || "Firecrawl search failed"));
  const found =
    provider === "brave_free"
      ? object(payload.web || {}).results
      : provider === "firecrawl"
        ? Array.isArray(payload.data)
          ? payload.data
          : object(payload.data || {}).web
        : payload.results;
  return rows(found)
    .slice(0, limit)
    .map((item, i) => {
      let description = item.description || "";
      if (provider === "deepseek")
        description =
          String(item.summary || "").trim() ||
          String(item.snippet || "").trim();
      else if (provider === "keenable")
        description = String(item.snippet || "").trim();
      else if (provider === "exa")
        description = Array.isArray(item.highlights)
          ? item.highlights.find((p) => String(p || "").trim()) || ""
          : "";
      else if (provider === "parallel")
        description = Array.isArray(item.excerpts)
          ? item.excerpts.find((p) => String(p || "").trim()) || ""
          : item.excerpts || "";
      else if (provider === "tavily" || provider === "searxng")
        description = item.content || "";
      return {
        title: String(item.title || ""),
        url: String(item.url || item.href || ""),
        description: String(description),
        position: Number(item.position) || i + 1,
      };
    })
    .filter((item) => item.url || item.title);
}
export function parseDuckDuckGo(html: string, limit: number): JsonObject[] {
  const $ = parseHtml(html),
    web: JsonObject[] = [];
  $(".result").each((_i, element) => {
    const item = $(element),
      anchor = item.find(".result__a"),
      raw = anchor.attr("href") || "";
    let url = raw;
    try {
      const target = new URL(raw, "https://duckduckgo.com");
      url = target.searchParams.get("uddg") || target.href;
    } catch {
      /* keep original */
    }
    if (anchor.text() && web.length < limit)
      web.push({
        title: anchor.text().trim(),
        url,
        description: item.find(".result__snippet").text().trim(),
        position: web.length + 1,
      });
  });
  return web;
}
export async function search(
  card: SearchCard,
  args: JsonObject,
  context: CapabilityContext = {},
): Promise<string> {
  const query = String(args.query || "").trim(),
    limit = Math.max(1, Math.min(10, Math.trunc(Number(args.limit) || 5)));
  if (!query) throw new Error("query must be a non-empty string");
  if (card.provider === "deepseek" && [...query].length > 128)
    throw new Error("query must be at most 128 characters");
  let url = card.endpoint,
    method = "POST",
    body: JsonObject = { query },
    headers: Record<string, string> = {
      "content-type": "application/json",
      "user-agent": `Linope-${card.provider}/1.0`,
    };
  if (card.provider === "ddgs") {
    url =
      "https://html.duckduckgo.com/html/?" + new URLSearchParams({ q: query });
    method = "GET";
  } else {
    if (!context.secrets) throw new DependencyUnavailable("secrets.resolve");
    const key = await context.secrets.resolve(card.api_key_env);
    if (!key) throw new Error(`missing ${card.api_key_env}`);
    if (card.provider === "brave_free") {
      method = "GET";
      url += "?" + new URLSearchParams({ q: query, count: String(limit) });
      headers["X-Subscription-Token"] = key;
    } else if (card.provider === "searxng") {
      if (!/^https?:\/\//.test(key))
        throw new Error("SEARXNG_URL must be an HTTP(S) URL");
      method = "GET";
      url =
        key.replace(/\/$/, "") +
        "/search?" +
        new URLSearchParams({ q: query, format: "json" });
    } else if (card.provider === "exa") {
      headers["x-api-key"] = key;
      body = {
        query,
        numResults: limit,
        contents: { highlights: { numSentences: 1, highlightsPerUrl: 1 } },
      };
    } else if (card.provider === "parallel") {
      headers["x-api-key"] = key;
      body = { objective: query, search_queries: [query], max_results: limit };
    } else if (card.provider === "keenable") {
      headers["X-API-Key"] = key;
      body = {
        query,
        max_results: limit,
        snippet_max_length: 500,
        disable_cards: true,
      };
    } else {
      headers.Authorization = `Bearer ${key}`;
      body =
        card.provider === "deepseek"
          ? { query, count: limit, need_content: true }
          : card.provider === "tavily"
            ? { query, max_results: limit, search_depth: "basic" }
            : { query, limit };
    }
  }
  const signal = context.signal
    ? AbortSignal.any([context.signal, AbortSignal.timeout(30000)])
    : AbortSignal.timeout(30000);
  const response = await fetch(url, {
    method,
    headers,
    redirect: "error",
    ...(method === "POST" ? { body: JSON.stringify(body) } : {}),
    signal,
  });
  if (!response.ok)
    throw new Error(
      `HTTP ${response.status}: ${(await response.text()).slice(0, 500)}`,
    );
  const web =
    card.provider === "ddgs"
      ? parseDuckDuckGo(await response.text(), limit)
      : normalize(card.provider, object(await response.json()), limit);
  return ok({ data: { web } });
}
export async function loadSearch(
  card: SearchCard,
  kind: string,
  body: unknown,
  _params: JsonObject = {},
  context: CapabilityContext = {},
) {
  if (kind !== "tool") throw new Error(`Unsupported resource kind: ${kind}`);
  try {
    return await search(
      card,
      typeof body === "string" ? { query: body } : object(body),
      context,
    );
  } catch (error) {
    return failure(error);
  }
}
