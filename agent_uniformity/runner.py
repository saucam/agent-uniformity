"""Sequential single-repo runner — clones, checks out the locked SHA, analyzes.

Lighter-weight than a full benchmark harness (no async parallelism, no
per-task wall-time, no cost tracker). Sufficient to reproduce any single
published number from scratch.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from agent_uniformity.analyze import analyze_repo, score_all
from agent_uniformity.schema import Language, RepoOutput, Task, TaskResult


def _capture_popularity(repo_url: str) -> dict[str, float]:
    """Pull stars / activity from GitHub API. Best-effort; returns {} on failure."""
    m = re.match(r"https://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$", repo_url)
    if not m:
        return {}
    owner, repo = m.group(1), m.group(2)
    try:
        out = subprocess.check_output(
            [
                "gh", "api", f"repos/{owner}/{repo}",
                "--jq",
                "{stars: .stargazers_count, issues_open: .open_issues_count}",
            ],
            text=True, stderr=subprocess.DEVNULL,
        )
        return json.loads(out)
    except (subprocess.CalledProcessError, json.JSONDecodeError, OSError, FileNotFoundError):
        return {}


def run_one(
    task: Task,
    output_dir: Path,
    per_language_thresholds: dict[Language, float] | None = None,
    keep_clone: bool = False,
) -> TaskResult:
    """Run one Task end-to-end. Writes <output_dir>/<task_id>.json on completion.

    Args:
        task: parsed Task (use load_tasks() to get the Q2-2026 sample).
        output_dir: where to write the per-task TaskResult JSON.
        per_language_thresholds: override DRY thresholds per language.
        keep_clone: if True, keep the cloned repo on disk (default delete).
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    errors: list[dict] = []

    ti = task.task_input
    work_dir = tempfile.mkdtemp(prefix="agent-uniformity-")
    repo = Path(work_dir) / "repo"
    try:
        try:
            subprocess.check_call(
                ["git", "clone", "--quiet", ti.repo_url, str(repo)],
                stderr=subprocess.DEVNULL,
            )
            subprocess.check_call(
                ["git", "checkout", "--quiet", ti.base_sha],
                cwd=str(repo), stderr=subprocess.DEVNULL,
            )
        except subprocess.CalledProcessError as e:
            errors.append({"stage": "clone", "type": "git_error", "message": str(e)})
            return _empty_result(task, errors, t0)

        out = analyze_repo(
            repo=repo,
            repo_slug=ti.repo,
            base_sha=ti.base_sha,
            per_language_thresholds=per_language_thresholds,
        )
        out.popularity = _capture_popularity(ti.repo_url)

        result = TaskResult(
            task_id=task.task_id,
            task_input=ti,
            ground_truth=task.ground_truth,
            output=out,
            latency_ms=int((time.time() - t0) * 1000),
            errors=errors,
        )

        # Write to disk
        scores = score_all(out)
        full_dump = result.model_dump()
        full_dump["scores"] = scores
        out_file = output_dir / f"{task.task_id}.json"
        out_file.write_text(json.dumps(full_dump, indent=2, default=str), encoding="utf-8")
        return result
    finally:
        if not keep_clone:
            shutil.rmtree(work_dir, ignore_errors=True)


def _empty_result(task: Task, errors: list[dict], t0: float) -> TaskResult:
    """Return a TaskResult with an empty RepoOutput when clone or analysis failed."""
    from agent_uniformity import __version__ as _av
    return TaskResult(
        task_id=task.task_id,
        task_input=task.task_input,
        ground_truth=task.ground_truth,
        output=RepoOutput(
            repo=task.task_input.repo,
            base_sha=task.task_input.base_sha,
            agent_uniformity_version=_av,
            semble_version="unknown",
            language_breakdown={},
            repo_ai_ratio_observed=0.0,
            function_count=0,
            dry_thresholds_used={},
            functions=[],
        ),
        latency_ms=int((time.time() - t0) * 1000),
        errors=errors,
    )


def load_tasks(tasks_file: Path | None = None) -> list[Task]:
    """Load the canonical Q2-2026 task list (48 repos with locked SHAs)."""
    if tasks_file is None:
        tasks_file = Path(__file__).parent.parent / "tasks" / "q2-2026.json"
    rows = json.loads(tasks_file.read_text(encoding="utf-8"))
    return [Task.model_validate(r) for r in rows]
