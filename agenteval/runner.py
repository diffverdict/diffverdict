"""Load suites, run agents against tasks (several trials each) and grade the traces."""

from __future__ import annotations

import datetime as dt
import glob
import json
import os
import shlex
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

from .graders import GradeContext
from .models import Task, Trace, TrialResult
from .scoring import grade_trace, summarize


# ---------------------------------------------------------------- loading

def load_tasks(paths: list[str]) -> tuple[str, dict[str, Task]]:
    """Accepts suite files, task files, directories or globs. Returns (suite name, tasks by id)."""
    name = "adhoc"
    tasks: dict[str, Task] = {}
    defaults: dict[str, Any] = {}

    def add_task_file(p: Path) -> None:
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
        items = data if isinstance(data, list) else [data]  # a file holds one task or a list of tasks
        for item in items:
            t = Task.from_dict({**defaults, **item}, str(p))
            if t.id in tasks:
                raise ValueError(f"duplicate task id {t.id} ({p})")
            tasks[t.id] = t

    def expand(entry: str, base: Path) -> list[Path]:
        p = Path(entry)
        if not p.is_absolute():
            p = base / p
        if p.is_dir():
            return sorted(p.glob("*.json"))
        hits = sorted(Path(x) for x in glob.glob(str(p)))
        if not hits:
            raise FileNotFoundError(entry)
        return hits

    for entry in paths:
        for p in expand(entry, Path.cwd()):
            with open(p, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and "suite" in data:
                name = data["suite"]
                defaults = data.get("defaults", {})
                for sub in data.get("tasks", []):
                    for tp in expand(sub, p.parent):
                        add_task_file(tp)
                defaults = {}
            else:
                add_task_file(p)
    if not tasks:
        raise ValueError("no tasks found")
    return name, tasks


def load_labels(path: str | None) -> dict[tuple[str, int, str], float]:
    labels: dict[tuple[str, int, str], float] = {}
    if not path or not os.path.exists(path):
        return labels
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                d = json.loads(line)
                labels[(d["task_id"], int(d.get("trial", 0)), d.get("grader", "human"))] = float(d["score"])
    return labels


# ---------------------------------------------------------------- running agents

def _prepare_workspace(task: Task, root: Path, trial: int) -> Path:
    ws = root / f"{task.id}__t{trial}"
    if ws.exists():
        shutil.rmtree(ws)
    if task.workspace_template:
        shutil.copytree(task.workspace_template, ws)
    else:
        ws.mkdir(parents=True)
    return ws


def _resolve_cmd(agent_cmd: str) -> list[str]:
    """The agent runs inside its workspace, so make relative file paths in the command absolute."""
    out = []
    for tok in shlex.split(agent_cmd):
        p = Path(tok)
        out.append(str(p.resolve()) if not p.is_absolute() and ("/" in tok or p.suffix) and p.exists() else tok)
    return out


def run_agent_once(agent_cmd: str, task: Task, trial: int, workspace: Path, trace_dir: Path, agent_name: str) -> Trace:
    """Run the agent as a subprocess.

    Contract (see README "Connecting your agent"):
      stdin                 the task request
      AGENTEVAL_TASK_FILE   JSON of the full task (request, context)
      AGENTEVAL_WORKSPACE   a fresh working directory for this trial (cwd as well)
      AGENTEVAL_TRACE_OUT   where to write the trace JSON (optional)
      AGENTEVAL_TRIAL       trial number
    If no trace is written, stdout is parsed as a trace JSON, else used as the final output.
    """
    trace_out = trace_dir / f"{task.id}__t{trial}.json"
    task_file = workspace.parent / f".{task.id}__t{trial}.task.json"
    task_file.write_text(json.dumps(task.to_dict(), indent=2))
    if trace_out.exists():
        trace_out.unlink()
    env = dict(os.environ, AGENTEVAL_TASK_FILE=str(task_file), AGENTEVAL_WORKSPACE=str(workspace),
               AGENTEVAL_TRACE_OUT=str(trace_out), AGENTEVAL_TRIAL=str(trial), AGENTEVAL_TASK_ID=task.id)
    start = time.monotonic()
    error = None
    stdout = stderr = ""
    try:
        proc = subprocess.run(_resolve_cmd(agent_cmd), input=task.request, capture_output=True, text=True,
                              cwd=workspace, env=env, timeout=task.timeout_s)
        stdout, stderr = proc.stdout, proc.stderr
        if proc.returncode != 0:
            last = [ln for ln in stderr.strip().splitlines() if ln.strip()][-1:] or [""]
            error = f"agent exited {proc.returncode}: {last[0][:300]}"
    except subprocess.TimeoutExpired:
        error = f"agent timed out after {task.timeout_s}s"
    latency = time.monotonic() - start

    trace: Trace | None = None
    if trace_out.exists():
        try:
            trace = Trace.load(trace_out)
        except (ValueError, json.JSONDecodeError) as exc:
            error = error or f"invalid trace file: {exc}"
    elif stdout.strip().startswith("{"):
        try:
            trace = Trace.from_dict({"task_id": task.id, **json.loads(stdout)})
        except (ValueError, json.JSONDecodeError):
            trace = None
    if trace is None:
        trace = Trace(task_id=task.id, final_output=stdout.strip())
    trace.task_id, trace.trial = task.id, trial
    trace.workspace = str(workspace)
    if trace.agent == "unknown":
        trace.agent = agent_name
    trace.usage.setdefault("latency_s", round(latency, 3))
    if error and not trace.error:
        trace.error = error
    trace_out.write_text(json.dumps(trace.to_dict(), indent=2, default=str))
    return trace


def run_suite(tasks: dict[str, Task], agent_cmd: str, out_dir: Path, trials: int, ctx: GradeContext,
              workers: int = 4, agent_name: str | None = None,
              progress: Callable[[TrialResult], None] | None = None) -> list[TrialResult]:
    out_dir = out_dir.resolve()
    trace_dir, ws_root = out_dir / "traces", out_dir / "workspaces"
    trace_dir.mkdir(parents=True, exist_ok=True)
    ws_root.mkdir(parents=True, exist_ok=True)
    agent_name = agent_name or agent_cmd

    def job(task: Task, trial: int) -> TrialResult:
        ws = _prepare_workspace(task, ws_root, trial)
        trace = run_agent_once(agent_cmd, task, trial, ws, trace_dir, agent_name)
        return grade_trace(trace, task, ctx, str(trace_dir / f"{task.id}__t{trial}.json"))

    results: list[TrialResult] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = [pool.submit(job, t, i) for t in tasks.values() for i in range(trials)]
        for fut in as_completed(futures):
            r = fut.result()
            results.append(r)
            if progress:
                progress(r)
    return sorted(results, key=lambda r: (r.task_id, r.trial))


def grade_traces(tasks: dict[str, Task], trace_paths: list[Path], ctx: GradeContext) -> list[TrialResult]:
    """Offline mode: grade traces you already have (from production, another harness, a framework)."""
    results = []
    for p in trace_paths:
        trace = Trace.load(p)
        task = tasks.get(trace.task_id)
        if task is None:
            print(f"warning: {p.name}: no task with id {trace.task_id!r}, skipped")
            continue
        results.append(grade_trace(trace, task, ctx, str(p)))
    return sorted(results, key=lambda r: (r.task_id, r.trial))


def build_results(suite: str, agent: str, tasks: dict[str, Task], results: list[TrialResult], ctx: GradeContext,
                  extra: dict[str, Any] | None = None) -> dict[str, Any]:
    from . import __version__

    return {
        "meta": {
            "suite": suite,
            "agent": agent,
            "created": dt.datetime.now().isoformat(timespec="seconds"),
            "agenteval_version": __version__,
            "judge": getattr(ctx.judge, "label", None),
            **(extra or {}),
        },
        "summary": summarize(results, tasks),
        "trials": [r.to_dict() for r in results],
    }
