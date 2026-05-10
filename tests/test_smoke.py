"""Smoke tests — verify imports + basic extract/blame/analyze work."""

from __future__ import annotations

import tempfile
from pathlib import Path


def test_imports() -> None:
    """All public modules import without error."""
    import agent_uniformity
    from agent_uniformity import analyze, blame, deep, extract, runner, schema
    assert agent_uniformity.__version__


def test_tasks_load() -> None:
    """The Q2-2026 task list parses and has the expected count."""
    from agent_uniformity.runner import load_tasks
    tasks = load_tasks()
    assert len(tasks) >= 40, f"expected at least 40 tasks, got {len(tasks)}"
    assert any(t.task_input.primary_language == "python" for t in tasks)
    assert any(t.task_input.primary_language == "rust" for t in tasks)
    # SHAs are locked
    for t in tasks:
        assert len(t.task_input.base_sha) == 40, t.task_id


def test_extract_python() -> None:
    """Python function extraction works on a small temp repo.

    Methodology v0.1.0 filters functions where `end - start >= 4` (i.e. ≥5
    source lines including the def). Lock-step with the inaugural run.
    """
    from agent_uniformity.extract import list_functions

    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "foo.py").write_text(
            "def hello(name):\n"
            '    """Greet."""\n'
            "    if name:\n"
            "        return f'hello {name}'\n"
            "    return 'hello world'\n",
            encoding="utf-8",
        )
        funcs = list_functions(d)
        assert any(f["name"] == "hello" for f in funcs), funcs


def test_extract_javascript() -> None:
    """JS function extraction via tree-sitter works."""
    from agent_uniformity.extract import list_functions

    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "foo.js").write_text(
            "function add(a, b) {\n"
            "  // pre-check\n"
            "  if (a < 0) {\n"
            "    return -1;\n"
            "  }\n"
            "  return a + b;\n"
            "}\n",
            encoding="utf-8",
        )
        funcs = list_functions(d)
        assert any(f["name"] == "add" for f in funcs), funcs


def test_blame_ai_commits_empty_repo() -> None:
    """collect_ai_commits returns empty set for non-git directory (graceful)."""
    from agent_uniformity.blame import collect_ai_commits
    with tempfile.TemporaryDirectory() as td:
        # not a git repo — blame should return empty, not crash
        result = collect_ai_commits(Path(td))
        assert result == set()
