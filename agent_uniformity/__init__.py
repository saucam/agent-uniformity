"""Reference implementation of the Agent Almanac Code Uniformity benchmark.

Public API:
    extract.list_functions(repo_path)
    blame.collect_ai_commits(repo_path)
    blame.blame_ai_lines(file, repo, ai_hashes)
    analyze.analyze_repo(repo_path, ...) -> RepoOutput
    runner.run_one(task) -> RepoOutput
    aggregate.aggregate(run_dir) -> writes analysis CSVs + hypotheses.json
    deep.deep_passes(run_dir) -> writes H4 + H5 CSVs
"""

__version__ = "0.1.0"

from agent_uniformity import analyze, blame, deep, extract, runner, schema
from agent_uniformity.analyze import analyze_repo
from agent_uniformity.runner import run_one
from agent_uniformity.schema import FunctionFact, RepoOutput

__all__ = [
    "analyze",
    "analyze_repo",
    "blame",
    "deep",
    "extract",
    "FunctionFact",
    "RepoOutput",
    "run_one",
    "runner",
    "schema",
    "__version__",
]
