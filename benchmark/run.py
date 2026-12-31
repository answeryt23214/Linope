"""每题使用独立且已配置模型的 LINOPE_WORKSPACE。--score-only 复用已有作答。

在 benchmark/.venv 下放置两个同名官方仓库，使用 Python 3.11+、duckdb、
asibench 0.3.0 和对应题目的依赖。ScienceAgentBench 会在本机重新执行生成的程序。

python benchmark/run.py sab 3
python benchmark/run.py asi robotics.ukf_bearing_only_tracking --level b1
"""
import argparse
import json
import os
import runpy
import shutil
import subprocess
import sys
from contextlib import chdir
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parent
SAB = ROOT / "ScienceAgentBench"


def submit(work, prompt):
    cli = ["node", ROOT.parent / "tui/bin.js", "--workspace", work]

    start = [*cli, "process", "start", "context_scheduler.linope_scheduler"]
    started = json.loads(subprocess.check_output(start))
    pid = str(started["processes"][0]["pid"])
    try:
        reply = subprocess.check_output([*cli, "load", "tool", pid, "with", "model", "--", prompt])
        (work / ".linope/answer.json").write_bytes(reply)
    finally:
        subprocess.run([*cli, "process", "stop", pid], stdout=subprocess.DEVNULL)
    if args.submit_only:
        sys.exit(0)


def science_tasks():
    import duckdb

    rows = duckdb.execute("""
        SELECT instance_id, task_inst, dataset_folder_tree, gold_program_name, eval_script_name
        FROM read_parquet(?) ORDER BY instance_id
    """, [str(SAB / "data/verified-*.parquet")])
    for task, instruction, tree, gold, evaluator in rows.fetchall():
        data = Path("benchmark/datasets") / tree.splitlines()[0].strip("|- /")
        program = "pred_" + gold
        prompt = (f"{instruction}\n\nDataset: {data.as_posix()}/\n{tree}"
                  f"\nSave a standalone Python program as {program} in the workspace root.")
        yield dict(id=task, data=data, program=program, prompt=prompt,
                   evaluator=SAB / "benchmark/eval_programs" / evaluator)


def science_task(task):
    for row in science_tasks():
        if row["id"] == int(task):
            return row
    raise SystemExit(f"Unknown verified instance: {task}")


def prepare_science(work, row):
    shutil.copytree(SAB / row["data"], work / row["data"])
    (work / "pred_results").mkdir()
    return row["prompt"]


def score_science(work, row, meta):
    # 只把提交的程序和原始输入放入新目录，执行结束后再提供官方判分文件。
    data, program = row["data"], row["program"]
    replay = Path(mkdtemp(dir=meta, prefix="eval-"))
    shutil.copytree(SAB / data, replay / data)
    (replay / "pred_results").mkdir()
    shutil.copyfile(work / program, replay / program)
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    subprocess.run([sys.executable, "-I", program], cwd=replay, env=env, check=True, timeout=900)
    evaluators = Path("benchmark/eval_programs")
    shutil.copytree(SAB / evaluators / "gold_results", replay / evaluators / "gold_results")
    sys.path.append(str(ROOT / ".venv/ScienceAgentBench"))  # gpt4_visual_judge
    with chdir(replay):
        passed, detail = runpy.run_path(str(row["evaluator"]))["eval"]()
    return {"instance_id": row["id"], "success": int(passed), "detail": detail}


def science(work):
    row = science_task(args.task)
    if not args.score_only:
        # Match the batch launcher and check any live kernel before copying data.
        os.environ["LINOPE_ROOT"] = subprocess.check_output(
            ["node", ROOT / "tool_host.mjs", "--sab-root", work], encoding="utf-8"
        ).strip()
        submit(work, prepare_science(work, row))
    return score_science(work, row, work / ".linope")


def asi(work):
    from ai4sci_bench.harbor_verify import verify_harbor_task

    instance = ROOT / "ASI-Bench/hf_instances_seed31415" / (args.task + "__seed31415")
    task = ROOT / ".venv/ASI-Bench/tasks" / Path(*args.task.split("."))
    if not (task / "task_eval.yaml").is_file():
        raise SystemExit(f"Missing ASI-Bench task: {task}")
    if not args.score_only:
        if (instance / "data").is_dir():
            shutil.copytree(instance / "data", work / "data")
        submit(work, (instance / f"prompt_{args.level}.md").read_text(encoding="utf-8"))
    out = Path(mkdtemp(dir=work / ".linope", prefix="eval-"))
    private = shutil.ignore_patterns(".linope", ".env", "data")
    shutil.copytree(work, out / "outputs", symlinks=True, ignore=private)
    return verify_harbor_task(task, instance, out / "outputs", args.level, out / "score")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["sab", "asi"])
    parser.add_argument("task", help="ScienceAgentBench instance ID or ASI-Bench task ID")
    parser.add_argument("--level", choices=["b1", "b2", "b3", "b4"], default="b1")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--submit-only", action="store_true")
    mode.add_argument("--score-only", action="store_true")
    args = parser.parse_args()
    if not os.getenv("LINOPE_WORKSPACE"):
        parser.error("请指定已配置模型的独立工作目录 LINOPE_WORKSPACE")
    workspace = Path(os.environ["LINOPE_WORKSPACE"]).resolve(strict=True)
    if not args.score_only and (".linope" in workspace.parts or
                                any(p.name not in {".linope", ".env"} for p in workspace.iterdir())):
        parser.error("每次答题请使用仅含配置的空工作区，路径不能位于 .linope 内")
    if args.score_only and not (workspace / ".linope/answer.json").is_file():
        parser.error("当前工作区没有已完成的 Linope 答复")
    result = (science if args.suite == "sab" else asi)(workspace)
    report = json.dumps(result, ensure_ascii=False, indent=2)
    (workspace / ".linope/score.json").write_text(report, encoding="utf-8")
    print(report)
