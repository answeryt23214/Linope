"""python benchmark/agentscope_run.py --prepare | sab <id> [--submit-only|--score-only]."""
import asyncio
import base64
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent

if __name__ == "__main__" and sys.argv[1:] != ["--worker"]:
    sys.exit(subprocess.call(["node", str(HERE / "tool_host.mjs"), *sys.argv[1:]]))

sys.path.insert(0, str(HERE.parent / "capability/agent-scope/src"))
from agentscope.message import ToolResultState
from agentscope.state import AgentState
from agentscope.tool._builtin._backend import BackendBase, ExecResult
from agentscope.tool._builtin._bash import Bash
from agentscope.tool._builtin._edit import Edit
from agentscope.tool._builtin._glob import Glob
from agentscope.tool._builtin._grep import Grep
from agentscope.tool._builtin._powershell import PowerShell
from agentscope.tool._builtin._read import Read
from agentscope.tool._builtin._write import Write


def request(op, **params):
    """The LP host binds the file and command grants for each delivery."""
    print(json.dumps(dict(op=op, **params)), flush=True)
    result = json.loads(input())
    if isinstance(result, dict) and "error" in result:
        raise RuntimeError(result["error"])
    return result


class GrantedBackend(BackendBase):
    os_name = os.name
    _path_module = os.path

    def __init__(self, name):
        # The separate image LP has read permission only. The authorized
        # handle already checked that these bytes came from a regular file.
        self.image = base64.b64decode(request("read")) if name == "read_image" else None

    async def file_exists(self, path):
        return self.image is not None or request("stat") is not None

    async def is_dir(self, path):
        return self.image is None and request("stat")["is_dir"]

    async def stat_mtime(self, path):
        return request("stat")["mtime_ms"] / 1000

    async def read_file(self, path):
        return self.image if self.image is not None else base64.b64decode(request("read"))

    async def write_file(self, path, data):
        request("write", text=data.decode("utf-8"))

    async def exec_shell(self, command, *, cwd=None, timeout=None):
        result = request("exec", argv=command, timeout=None if timeout is None else round(timeout * 1000))
        return ExecResult(result["exitCode"], result["stdout"].encode(), result["stderr"].encode())


async def invoke(name, args, cwd, state):
    backend = GrantedBackend(name)
    extra = {}
    if name in ("read", "read_image", "write", "edit"):
        tool = {"read": Read, "read_image": Read, "write": Write, "edit": Edit}[name](backend=backend)
        extra["_agent_state"] = None if name == "read_image" else state
    elif name in ("grep", "find"):
        # These two tools receive only a staged directory of authorized files.
        tool = Grep() if name == "grep" else Glob()
        if name == "grep" and "include" in args:
            args = {"glob": args["include"], "output_mode": "content", **args}
    elif name in ("bash", "pwsh"):
        tool = (Bash if name == "bash" else PowerShell)(backend=backend, cwd=cwd)
        if "timeoutMs" in args:
            args = {"timeout": args["timeoutMs"], **args}
    else:
        raise ValueError("Unknown AgentScope tool")

    params = {key: args[key] for key in tool.input_schema["properties"] if key in args}
    reply = await tool(**params, **extra)
    chunks = [chunk async for chunk in reply] if inspect.isasyncgen(reply) else [reply]
    blocks = [block for chunk in chunks for block in chunk.content]
    text = "\n".join(block.text for block in blocks if block.type == "text")
    if any(chunk.state == ToolResultState.ERROR for chunk in chunks):
        raise RuntimeError(text)
    if name == "read_image":
        image = next((block.source for block in blocks if block.type == "data"), None)
        if not image or not image.media_type.startswith("image/"):
            raise ValueError("Expected a supported image")
        return dict(mediaType=image.media_type, data=image.data)
    if name == "read":
        if any(block.type == "data" for block in blocks):
            raise ValueError("Use read_image for images")
        result = dict(path=args["file_path"], content=text)
        limit = args.get("limit", 2000)
        next_line = args.get("offset", 1) + limit
        cached = next((entry for entry in state.tool_context.read_file_cache
                       if entry.file_path == args["file_path"]), None)
        if (len(cached.lines) >= next_line if cached else len(text.splitlines()) >= limit):
            result["next_offset"] = next_line
        return result
    return dict(text=text)


if __name__ == "__main__":
    # AgentScope uses its file cache as proof of read before write/edit.
    # This state belongs to the LP instance and never runs an Agent.
    state = AgentState()
    with asyncio.Runner() as runner:
        for line in sys.stdin:
            try:
                result = runner.run(invoke(**json.loads(line), state=state))
                print(json.dumps(dict(result=result)), flush=True)
            except Exception as error:
                print(json.dumps(dict(error=str(error))), flush=True)
