"""CLI for agent-uniformity.

    agent-uniformity tasks
    agent-uniformity run-one <task_id> [--output DIR]
    agent-uniformity run-all [--output DIR]
    agent-uniformity aggregate <run_dir>
    agent-uniformity deep <run_dir>
"""

from __future__ import annotations

import sys
from pathlib import Path

import click

from agent_uniformity import __version__
from agent_uniformity.aggregate import aggregate as _aggregate
from agent_uniformity.deep import deep_passes
from agent_uniformity.runner import load_tasks, run_one


@click.group()
@click.version_option(__version__, prog_name="agent-uniformity")
def cli() -> None:
    """Reference implementation for the Agent Almanac Code Uniformity benchmark."""


@cli.command("tasks")
def tasks_cmd() -> None:
    """List the canonical Q2-2026 task IDs (48 repos with locked SHAs)."""
    for t in load_tasks():
        click.echo(
            f"{t.task_id:48s}  lang={t.task_input.primary_language:10s}  "
            f"bucket={t.ground_truth.expected_ai_bucket}"
        )


@cli.command("run-one")
@click.argument("task_id")
@click.option(
    "--output", "output", type=click.Path(file_okay=False, path_type=Path),
    default=Path("./agent-uniformity-out"),
    help="Where to write the per-task JSON.",
)
@click.option(
    "--keep-clone", is_flag=True,
    help="Keep the cloned repo on disk (default: delete after analysis).",
)
def run_one_cmd(task_id: str, output: Path, keep_clone: bool) -> None:
    """Run analysis on one repo by task_id, write <output>/<task_id>.json."""
    tasks = {t.task_id: t for t in load_tasks()}
    if task_id not in tasks:
        click.echo(f"unknown task_id: {task_id}", err=True)
        click.echo("Use `agent-uniformity tasks` to list valid IDs.", err=True)
        sys.exit(2)
    task = tasks[task_id]
    click.echo(f"running {task_id}: {task.task_input.repo_url}@{task.task_input.base_sha[:8]}")
    result = run_one(task, output, keep_clone=keep_clone)
    click.echo(
        f"wrote {output}/{task_id}.json  "
        f"function_count={result.output.function_count}  "
        f"repo_ai_ratio_observed={result.output.repo_ai_ratio_observed:.3f}  "
        f"latency_ms={result.latency_ms}"
    )


@cli.command("run-all")
@click.option(
    "--output", "output", type=click.Path(file_okay=False, path_type=Path),
    default=Path("./agent-uniformity-out"),
)
@click.option(
    "--limit", type=int, default=None,
    help="Run only the first N tasks (useful for sampling / debugging).",
)
def run_all_cmd(output: Path, limit: int | None) -> None:
    """Run analysis on all 48 tasks sequentially. ~6-8 hours on a laptop."""
    tasks = load_tasks()
    if limit:
        tasks = tasks[:limit]
    click.echo(f"running {len(tasks)} tasks → {output}")
    for i, task in enumerate(tasks, 1):
        click.echo(f"[{i}/{len(tasks)}] {task.task_id}")
        try:
            result = run_one(task, output)
            click.echo(
                f"    function_count={result.output.function_count}  "
                f"latency_ms={result.latency_ms}"
            )
        except Exception as e:  # noqa: BLE001
            click.echo(f"    ERROR: {e}", err=True)


@cli.command("aggregate")
@click.argument("run_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
def aggregate_cmd(run_dir: Path) -> None:
    """Aggregate <run_dir>/*.json → <run_dir>/analysis/{summary,by_language,...}.csv."""
    out_dir = _aggregate(run_dir)
    click.echo(f"wrote → {out_dir}")


@cli.command("deep")
@click.argument("run_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
def deep_cmd(run_dir: Path) -> None:
    """Run H4 + H5 deep-pass analyses; update hypotheses.json."""
    out_dir = deep_passes(run_dir)
    click.echo(f"updated → {out_dir}/hypotheses.json + H4_*.csv + H5_*.csv")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
