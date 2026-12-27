import { errorText } from "../../../types.js";
export async function run_summary_generation(
  prompt: string,
  o: {
    llm: (prompt: string) => unknown | Promise<unknown>;
    response_text: (response: unknown) => string;
    think_stripper: (text: string) => string;
    redactor: (text: string) => string;
    normalize_summary: (text: string) => string;
    ground_summary?: (text: string) => string;
    validate_summary?: (text: string) => void;
  },
) {
  try {
    const response = await o.llm(prompt),
      raw = o.response_text(response);
    if (typeof raw !== "string")
      throw new TypeError("response_text must return string");
    if (!raw.trim()) throw new Error("summary LLM returned empty content");
    let body = o.think_stripper(raw).trim() || raw.trim();
    body = o.redactor(body);
    if (o.ground_summary) body = o.ground_summary(body);
    o.validate_summary?.(body);
    return {
      ok: true,
      summary: o.normalize_summary(body),
      body,
      response,
      error: null,
      error_type: null,
      sources: (o as { sources?: unknown }).sources ?? null,
      producer: { kind: "model" },
    };
  } catch (error) {
    return {
      ok: false,
      summary: null,
      body: null,
      response: null,
      error: errorText(error),
      error_type: error instanceof Error ? error.name : "Error",
    };
  }
}
