"""Git blame + AI-commit detection.

A commit is AI-authored if any of:
  - Commit message contains "Co-Authored-By: Claude"
  - Commit message contains "Generated with [Claude Code]"
  - Author name matches a parenthetical AI tag: (aider), (claude-...), etc.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

_AI_AUTHOR_TAGS = (
    "(aider)",
    "(claude-",
    "(claude-sonnet",
    "(claude-opus",
    "(sonnet-",
    "(opus-",
    "(gpt-",
)


def _is_ai_commit_message(msg: str) -> bool:
    return "Co-Authored-By: Claude" in msg or "Generated with [Claude Code]" in msg


def _is_ai_author_name(name: str) -> bool:
    name = (name or "").lower()
    return any(t in name for t in _AI_AUTHOR_TAGS)


def collect_ai_commits(repo: Path) -> set[str]:
    """Return the set of all commit SHAs in the repo classified as AI-authored.

    Walks `git log --all` once. For each commit, checks the message footer
    and the author name. Returns a set of SHAs.
    """
    try:
        out = subprocess.check_output(
            ["git", "log", "--all", "--format=%H%x00%an%x00%B%x1e"],
            cwd=str(repo), text=True, errors="replace",
        )
    except subprocess.CalledProcessError:
        return set()
    ai: set[str] = set()
    for entry in out.split("\x1e"):
        entry = entry.strip("\n")
        if not entry:
            continue
        parts = entry.split("\x00", 2)
        if len(parts) < 3:
            continue
        sha, author, body = parts[0], parts[1], parts[2]
        if _is_ai_commit_message(body) or _is_ai_author_name(author):
            ai.add(sha)
    return ai


def blame_ai_lines(
    file_rel: str, repo: Path, ai_hashes: set[str]
) -> dict[int, bool]:
    """For one file, return {line_no: is_ai_authored}.

    Uses `git blame --line-porcelain` to attribute each line to a commit, then
    looks the commit up in the AI-hashes set.
    """
    try:
        out = subprocess.check_output(
            ["git", "blame", "--line-porcelain", file_rel],
            cwd=str(repo), stderr=subprocess.DEVNULL, text=True, errors="replace",
        )
    except subprocess.CalledProcessError:
        return {}
    bmap: dict[int, bool] = {}
    cur_sha: str | None = None
    line_no = 0
    for line in out.splitlines():
        if not line.startswith("\t") and " " in line:
            head = line.split(" ", 1)[0]
            if len(head) == 40 and all(c in "0123456789abcdef" for c in head):
                cur_sha = head
        elif line.startswith("\t"):
            line_no += 1
            bmap[line_no] = (cur_sha in ai_hashes) if cur_sha else False
    return bmap
