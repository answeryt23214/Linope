"""ScienceAgentBench 单题入口。批量运行见 ScienceAgentBench-DSH.ps1。

python benchmark/run_dsh.py sab 3 --workspace path/to/q003 --submit-only
python benchmark/run_dsh.py sab 3 --workspace path/to/q003 --score-only

DSH 单独使用 benchmark/.venv/dsh-python。初次创建环境可在项目根目录执行
uv venv --python 3.13.2 benchmark/.venv/dsh-python
uv pip install --python benchmark/.venv/dsh-python/Scripts/python.exe --link-mode copy -r benchmark/requirements-sab.txt

需要 Node.js 和 @deepseek-ai/dsh。可用 DSH_CLI 指定
@deepseek-ai/dsh/lib/bin.js，或在 benchmark/.venv/dsh 下安装该包。
作答优先使用 DEEPSEEK_API_KEY。项目 .env 中的 OPENAI_API_KEY 沿用 Linope
对照实验的约定，仅适用于此项配置为 DeepSeek 密钥的环境。
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from run import ROOT, SAB, prepare_science, science_task, science_tasks, score_science

MODEL = "deepseek-flash"
DSH_VENV = ROOT / ".venv/dsh-python"
# 沿用 DSH 对照实验的单会话设置，保留原生文件和 Shell 工具。
DISABLED = (
    "session-title-llm", "session-log-deepseek", "plugin-package-inventory-deepseek",
    "web", "web-search-deepseek", "web-deepseek-api", "web-fetch-http", "tool-web",
    "tool-plugin-manager", "tool-agent-team", "tool-subagent", "tool-subagent-fork",
    "tool-subagent-control", "tool-workflow", "tool-skill",
)


def use_dsh_python():
    """单题、批量、Shell 和官方重跑都使用同一套 DSH 专属依赖。"""
    python = DSH_VENV / "Scripts/python.exe"
    if not python.is_file():
        raise SystemExit(f"找不到 DSH Python 环境 {python}，创建命令见 run_dsh.py 顶部。")
    if Path(sys.executable) == python and Path(sys.prefix) != DSH_VENV:
        raise SystemExit(f"DSH 虚拟环境配置异常，实际 sys.prefix 为 {sys.prefix}")
    if Path(sys.prefix) != DSH_VENV or not sys.flags.ignore_environment:
        raise SystemExit(subprocess.call([python, "-B", "-E", "-s", "-X", "utf8", *sys.argv]))
    # 终端可能已激活 Linope。也从子进程的搜索路径中去掉旧环境。
    excluded = {python.parent, ROOT / ".venv/python/Scripts"}
    if os.getenv("VIRTUAL_ENV"):
        excluded.add(Path(os.environ["VIRTUAL_ENV"]) / "Scripts")
    paths = [p for p in os.get_exec_path() if p and Path(p.strip('"')) not in excluded]
    os.environ["PATH"] = os.pathsep.join([str(python.parent), *paths])
    os.environ["VIRTUAL_ENV"] = str(DSH_VENV)
    os.environ["PYTHONUTF8"] = "1"


def visual(row):
    return "gpt4_visual_judge" in row["evaluator"].read_text(encoding="utf-8")


def manifest():
    items = []
    for row in science_tasks():
        if not (SAB / row["data"]).is_dir():
            raise SystemExit(f"Missing dataset: {row['data']}")
        items.append(dict(id=row["id"], program=row["program"], vision=visual(row)))
    if [item["id"] for item in items] != list(range(1, 103)):
        raise SystemExit("Expected ScienceAgentBench verified IDs 1–102")
    packages = ("torch", "rasterio", "numpy", "pandas", "sklearn", "scipy", "openai")
    print(json.dumps(dict(items=items, missing=[p for p in packages if not importlib.util.find_spec(p)])))


def dsh_config():
    entry = "node_modules/@deepseek-ai/dsh/lib/bin.js"
    if os.getenv("DSH_CLI"):
        cli = Path(os.environ["DSH_CLI"]).resolve()
    else:
        # 优先使用 benchmark 的安装，也可以复用本机已有的 DSH 测试环境。
        roots = (ROOT / ".venv/dsh", ROOT, ROOT.parent, ROOT.parent / ".linope/validation/dsh-swe/cli")
        cli = next((root / entry for root in roots if (root / entry).is_file()), None)
    node = shutil.which("node")
    if not node or not cli or not cli.is_file():
        raise ValueError("需要 Node.js 和 DSH。请设置 DSH_CLI 或执行 npm install --prefix "
                         "benchmark/.venv/dsh @deepseek-ai/dsh@0.3.0-rc.4")
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        from dotenv import dotenv_values
        values = dotenv_values(ROOT.parent / ".env", interpolate=False)
        key = values.get("DEEPSEEK_API_KEY") or values.get("OPENAI_API_KEY")
    if not key:
        raise ValueError("请设置 DEEPSEEK_API_KEY 或配置项目 .env 中的 DeepSeek 密钥")
    return node, cli, key


def submit(work, meta, row, config):
    node, cli, key = config
    prompt = prepare_science(work, row)
    patch = meta / "headless.yml"
    settings = [dict(id=name, disabled=True) for name in DISABLED]
    settings.append(dict(id="agent-default-model", config=dict(provider="deepseek-official", model=MODEL)))
    patch.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    env = {k: os.environ[k] for k in (
        "SYSTEMROOT", "COMSPEC", "PATH", "PATHEXT", "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)",
        "TEMP", "TMP", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "SYSTEMDRIVE", "LANG",
        "OS", "PROCESSOR_ARCHITECTURE", "PYTHONUTF8", "VIRTUAL_ENV",
    ) if k in os.environ}
    # 起始环境未安装 pip，系统 pip 和 uv 如需安装依赖也应指向 DSH。
    env.update(PIP_PYTHON=sys.executable, UV_PYTHON=sys.executable, UV_LINK_MODE="copy")
    env.update(DSH_HOME=str(meta / "home"), DSH_TELEMETRY_DISABLED="1", DEEPSEEK_API_KEY=key)
    cmd = [node, cli, "headless", "--patch", patch, "--json",
           "--permission-mode", "workspace-write", "--approval-policy", "never", "-"]
    final = None
    with subprocess.Popen(cmd, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc, (meta / "events.jsonl").open("wb") as log:
        proc.stdin.write(prompt.encode("utf-8"))
        proc.stdin.close()
        for line in proc.stdout:
            line = line.replace(key.encode("utf-8"), b"[redacted]")
            try:
                event = json.loads(line)
            except ValueError:
                event = {"type": "diagnostic", "text": line.decode("utf-8", "replace").rstrip()}
            log.write(json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n")
            log.flush()
            if isinstance(event, dict) and event.get("type") == "final":
                final = event
    if proc.returncode or not final or final.get("reason", {}).get("kind") != "completed":
        raise SystemExit(f"DSH did not complete (exit {proc.returncode}). See {meta / 'events.jsonl'}")
    answer = {**final, "instance_id": row["id"], "model": MODEL, "python": sys.executable}
    save(meta / "answer.json", answer)


def save(path, value):
    report = json.dumps(value, ensure_ascii=False, indent=2)
    temp = path.with_suffix(".tmp")
    temp.write_text(report, encoding="utf-8")
    temp.replace(path)


def main():
    use_dsh_python()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["sab"])
    parser.add_argument("task", type=int, nargs="?")
    parser.add_argument("--workspace", default=os.getenv("DSH_WORKSPACE"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--submit-only", action="store_true")
    mode.add_argument("--score-only", action="store_true")
    args = parser.parse_args()
    if args.list:
        return manifest()
    if args.task is None or not args.workspace:
        parser.error("请指定题号和独立工作目录 --workspace 或 DSH_WORKSPACE")
    row = science_task(args.task)
    work = Path(args.workspace).resolve()
    meta = work / ".dsh"
    if args.score_only:
        answer = meta / "answer.json"
        if not answer.is_file() or json.loads(answer.read_text(encoding="utf-8"))["instance_id"] != args.task:
            parser.error("当前工作区没有该题已完成的 DSH 答复")
    else:
        if work.exists() and any(work.iterdir()):
            parser.error("每次答题请使用空工作区")
        try:
            config = dsh_config()
        except ValueError as exc:
            parser.error(str(exc))
        meta.mkdir(parents=True)
        submit(work, meta, row, config)
        if args.submit_only:
            return
    if visual(row) and not os.getenv("OPENAI_API_KEY"):
        print("judge_pending")
        return
    result = score_science(work, row, meta)
    save(meta / "score.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
