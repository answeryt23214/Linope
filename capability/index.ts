import type { Capability, CapabilityContext } from "./types.js";
import metadata from "./metadata.json" with { type: "json" };
import { schemas } from "./tools/schema.js";
import * as m0 from "./context_scheduler/seat_plugin.js";
import * as m1 from "./context_scheduler/kernel_scheduler_plugin.js";
import * as m2 from "./context_scheduler/pi/index.js";
import * as m3 from "./sandbox/sandbox/src/sandbox_plugin.js";
import * as m4 from "./tools/agent_tools/interaction_tools/ask_user_plugin.js";
import * as m5 from "./tools/agent_tools/shell_tools/bash_plugin.js";
import * as m6 from "./tools/agent_tools/shell_tools/bash_persistent_plugin.js";
import * as m7 from "./tools/agent_tools/web_search_tools/brave_free_plugin.js";
import * as m8 from "./tools/agent_tools/web_search_tools/ddgs_plugin.js";
import * as m9 from "./tools/agent_tools/web_search_tools/deepseek_plugin.js";
import * as m10 from "./tools/agent_tools/file_tools/edit_plugin.js";
import * as m11 from "./tools/agent_tools/web_search_tools/exa_plugin.js";
import * as m12 from "./tools/agent_tools/web_search_tools/firecrawl_plugin.js";
import * as m13 from "./tools/agent_tools/file_tools/glob_plugin.js";
import * as m14 from "./tools/agent_tools/file_tools/grep_plugin.js";
import * as m15 from "./tools/agent_tools/web_search_tools/keenable_plugin.js";
import * as m16 from "./tools/agent_tools/file_tools/list_dir_plugin.js";
import * as m17 from "./tools/external_tools/mcp/mcp_tool_manager_plugin.js";
import * as m18 from "./tools/agent_tools/web_search_tools/parallel_plugin.js";
import * as m19 from "./tools/agent_tools/shell_tools/pwsh_plugin.js";
import * as m20 from "./tools/agent_tools/file_tools/read_plugin.js";
import * as m21 from "./tools/agent_tools/file_tools/read_image_plugin.js";
import * as m22 from "./tools/agent_tools/code_tools/run_code_plugin.js";
import * as m23 from "./tools/agent_tools/web_search_tools/searxng_plugin.js";
import * as m24 from "./tools/agent_tools/file_tools/str_replace_editor_plugin.js";
import * as m25 from "./tools/agent_tools/web_search_tools/tavily_plugin.js";
import * as m26 from "./tools/agent_tools/terminal_tools/terminal_close_session_plugin.js";
import * as m27 from "./tools/agent_tools/terminal_tools/terminal_desktop_plugin.js";
import * as m28 from "./tools/agent_tools/terminal_tools/terminal_list_plugin.js";
import * as m29 from "./tools/agent_tools/terminal_tools/terminal_open_plugin.js";
import * as m30 from "./tools/agent_tools/terminal_tools/terminal_read_session_plugin.js";
import * as m31 from "./tools/agent_tools/terminal_tools/terminal_send_plugin.js";
import * as m32 from "./tools/agent_tools/terminal_tools/terminal_signal_plugin.js";
import * as m33 from "./tools/agent_tools/file_tools/write_plugin.js";
import * as m34 from "./model/model_provider/openai_chat_model/openai_chat_model_plugin.js";
import * as m35 from "./model/model_provider/openai_response_model/openai_response_model_plugin.js";
import * as m36 from "./model/model_provider/anthropic_model/anthropic_model_plugin.js";
import * as m37 from "./model/model_provider/gemini_model/gemini_model_plugin.js";
import * as m38 from "./context/context_compression/sliding_window/capability_profile.js";
import * as m39 from "./context/context_compression/semantic_compression/capability_profile.js";
import * as m40 from "./context/context_compression/summary_compression/capability_profile.js";
import * as m41 from "./workspace/src/workspace_plugin.js";
import * as m42 from "./tools/agent_tools/file_tools/file_plugin.js";
type Loader = Capability["load"];
export const loaders: Readonly<Record<string, Loader>> = {
  context_scheduler: m0.load,
  "context_scheduler.kernel_scheduler": m1.load,
  context_scheduler_pi: m2.load,
  "sandbox.sandbox": m3.load,
  "tools.ask_user": m4.load,
  "tools.bash": m5.load,
  "tools.bash_persistent": m6.load,
  "tools.brave_free": m7.load,
  "tools.ddgs": m8.load,
  "tools.deepseek": m9.load,
  "tools.edit": m10.load,
  "tools.exa": m11.load,
  "tools.firecrawl": m12.load,
  "tools.glob": m13.load,
  "tools.grep": m14.load,
  "tools.keenable": m15.load,
  "tools.list_dir": m16.load,
  "tools.mcp_tool_manager": m17.load,
  "tools.parallel": m18.load,
  "tools.pwsh": m19.load,
  "tools.read": m20.load,
  "tools.read_image": m21.load,
  "tools.run_code": m22.load,
  "tools.searxng": m23.load,
  "tools.str_replace_editor": m24.load,
  "tools.tavily": m25.load,
  "tools.terminal_close_session": m26.load,
  "tools.terminal_desktop": m27.load,
  "tools.terminal_list": m28.load,
  "tools.terminal_open": m29.load,
  "tools.terminal_read_session": m30.load,
  "tools.terminal_send": m31.load,
  "tools.terminal_signal": m32.load,
  "tools.write": m33.load,
  "model.openai_chat_model": m34.load,
  "model.openai_response_model": m35.load,
  "model.anthropic_model": m36.load,
  "model.gemini_model": m37.load,
  "context.sliding_window": m38.load,
  "context.semantic_compression": m39.load,
  "context.summary_compression": m40.load,
  "workspace.docker": m41.load,
  "tools.file_ops": m42.load,
};
export function createCapability(
  name: string,
  context: CapabilityContext = {},
): Capability {
  const loader = loaders[name];
  if (!loader) throw new Error(`Unknown capability: ${name}`);
  if (name === "tools.bash_persistent") {
    const run = m6.create(context);
    return {
      name,
      schemas: schemas(name),
      load: (kind, body, params) => run(kind, body, params),
    };
  }
  if (name === "tools.file_ops") {
    const tools = m42.create(context);
    return {
      name,
      schemas: schemas(name),
      load: (kind, body) => tools.load(kind, body),
    };
  }
  return {
    name,
    schemas: schemas(name),
    load: (kind, body, params = {}, dependencies = context) =>
      loader(kind, body, params, dependencies),
  };
}
export { metadata };
export * from "./types.js";
export {
  discover_model_cards,
  load_card,
  context_limit,
} from "./model/catalog.js";
export { TerminalService } from "./tools/agent_tools/terminal_tools/terminal_plugin.js";
export { SandboxFileAccess, resolve_policy } from "./sandbox/access.js";
export { createCommands } from "./sandbox/commands.js";
