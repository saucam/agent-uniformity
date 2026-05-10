"""Function extraction across Python (stdlib ast) and TS/JS/Go/Rust (tree-sitter)."""

from __future__ import annotations

import ast as py_ast
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from agent_uniformity.schema import Language

# ---------------------------------------------------------------------------
# Path filters
# ---------------------------------------------------------------------------

SKIP_SEGMENTS: set[str] = {
    "test", "tests", "spec", "__tests__", "vendor",
    "node_modules", "dist", "build", "__pycache__",
    "venv", ".venv", "migrations", "examples", "example",
}


def _detect_language(path: Path) -> Language | None:
    ext_map: dict[str, Language] = {
        ".py": "python",
        ".ts": "typescript", ".tsx": "typescript",
        ".js": "javascript", ".jsx": "javascript",
        ".mjs": "javascript", ".cjs": "javascript",
        ".go": "go",
        ".rs": "rust",
    }
    return ext_map.get(path.suffix.lower())


def _is_test_file(path: Path) -> bool:
    """Per-language test-file conventions not covered by directory skip."""
    name = path.name.lower()
    if name.endswith("_test.go"):
        return True
    for sep in (".test.", ".spec."):
        if sep in name and name.rsplit(".", 1)[-1] in {
            "js", "jsx", "ts", "tsx", "mjs", "cjs"
        }:
            return True
    return False


# ---------------------------------------------------------------------------
# Python extraction (stdlib ast + radon for cc)
# ---------------------------------------------------------------------------

def _python_cc_index(source: str) -> dict[str, float]:
    """Return {name -> cyclomatic_complexity} for top-level + class methods."""
    try:
        from radon.complexity import cc_visit
        items = cc_visit(source)
    except Exception:
        return {}
    out: dict[str, float] = {}
    for it in items:
        name = getattr(it, "name", None)
        if not name:
            continue
        bare = name.split(".")[-1]
        out.setdefault(bare, float(it.complexity))
        out[name] = float(it.complexity)
    return out


def _comment_density(body_lines: list[str]) -> float:
    """Fraction of non-blank lines that are #-comments. Python only."""
    non_blank = [ln for ln in body_lines if ln.strip()]
    if not non_blank:
        return 0.0
    comment = sum(1 for ln in non_blank if ln.lstrip().startswith("#"))
    return comment / len(non_blank)


def _list_python_functions(py: Path, repo_root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        text = py.read_text(encoding="utf-8", errors="replace")
        tree = py_ast.parse(text, filename=str(py))
    except (SyntaxError, UnicodeDecodeError):
        return items

    cc_lookup = _python_cc_index(text)
    src_lines = text.splitlines()
    for node in py_ast.walk(tree):
        if isinstance(node, (py_ast.FunctionDef, py_ast.AsyncFunctionDef)):
            if node.name.startswith("_") and not node.name.startswith("__"):
                continue
            start = node.lineno
            end = node.end_lineno or start + 1
            if end - start < 4:
                continue
            fn_lines = src_lines[start - 1: end]
            body = "\n".join(fn_lines)
            items.append({
                "file": str(py.relative_to(repo_root)),
                "name": node.name,
                "line_start": start,
                "line_end": end,
                "body": body,
                "language": "python",
                "cyclomatic_complexity": cc_lookup.get(node.name),
                "comment_density": _comment_density(fn_lines),
            })
    return items


# ---------------------------------------------------------------------------
# Tree-sitter extraction for non-Python languages.
# ---------------------------------------------------------------------------

_TS_FUNCTION_NODE_TYPES: dict[Language, set[str]] = {
    "javascript": {
        "function_declaration", "function_expression",
        "arrow_function", "method_definition", "generator_function",
        "generator_function_declaration",
    },
    "typescript": {
        "function_declaration", "function_expression", "function_signature",
        "arrow_function", "method_definition", "method_signature",
        "generator_function", "generator_function_declaration",
    },
    "go": {
        "function_declaration", "method_declaration",
    },
    "rust": {
        "function_item",
    },
}

_TS_PACK_KEY: dict[Language, str] = {
    "javascript": "javascript",
    "typescript": "typescript",
    "go": "go",
    "rust": "rust",
}

_TS_PARSERS: dict[str, Any] = {}


def _get_ts_parser(lang_key: str) -> Any | None:
    if lang_key in _TS_PARSERS:
        return _TS_PARSERS[lang_key]
    try:
        from tree_sitter_language_pack import get_parser
        parser = get_parser(lang_key)
    except (ImportError, Exception):
        parser = None
    _TS_PARSERS[lang_key] = parser
    return parser


def _ts_node_name(node: Any, src_bytes: bytes) -> str:
    name_node = node.child_by_field_name("name") if hasattr(node, "child_by_field_name") else None
    if name_node is not None:
        return src_bytes[name_node.start_byte:name_node.end_byte].decode(
            "utf-8", errors="replace"
        )
    for ch in node.children:
        if ch.type in (
            "identifier", "property_identifier", "type_identifier",
            "field_identifier", "shorthand_property_identifier",
        ):
            return src_bytes[ch.start_byte:ch.end_byte].decode("utf-8", errors="replace")
    return "<anonymous>"


def _ts_walk(root: Any, types: set[str]) -> Iterator[Any]:
    stack = [root]
    while stack:
        n = stack.pop()
        if n.type in types:
            yield n
        stack.extend(reversed(n.children))


def _ts_comment_density(node: Any, src_bytes: bytes, language: Language) -> float:
    src = src_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
    non_blank = [ln for ln in src.splitlines() if ln.strip()]
    if not non_blank:
        return 0.0
    if language in {"javascript", "typescript", "go", "rust"}:
        comment = sum(1 for ln in non_blank if ln.lstrip().startswith("//"))
    else:
        comment = sum(1 for ln in non_blank if ln.lstrip().startswith("#"))
    return comment / len(non_blank)


def _list_functions_via_treesitter(
    py: Path, repo_root: Path, language: Language
) -> list[dict[str, Any]]:
    if language not in _TS_FUNCTION_NODE_TYPES:
        return []
    pack_key = _TS_PACK_KEY.get(language)
    if pack_key is None:
        return []
    parser = _get_ts_parser(pack_key)
    if parser is None:
        return []

    try:
        text = py.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    src_bytes = text.encode("utf-8", errors="replace")
    try:
        tree = parser.parse(src_bytes)
    except Exception:
        return []

    items: list[dict[str, Any]] = []
    src_lines = text.splitlines()
    function_types = _TS_FUNCTION_NODE_TYPES[language]

    for node in _ts_walk(tree.root_node, function_types):
        name = _ts_node_name(node, src_bytes)
        if name == "<anonymous>" and language in {"javascript", "typescript"}:
            continue
        if (
            language in {"javascript", "typescript", "rust"}
            and name.startswith("_")
            and not name.startswith("__")
        ):
            continue
        start = node.start_point[0] + 1
        end = node.end_point[0] + 1
        if end - start < 4:
            continue
        fn_lines = src_lines[start - 1: end]
        body = "\n".join(fn_lines)
        items.append({
            "file": str(py.relative_to(repo_root)),
            "name": name,
            "line_start": start,
            "line_end": end,
            "body": body,
            "language": language,
            "cyclomatic_complexity": None,
            "comment_density": _ts_comment_density(node, src_bytes, language),
        })
    return items


# ---------------------------------------------------------------------------
# Top-level: walk a repo and yield all eligible functions.
# ---------------------------------------------------------------------------

def list_functions(repo_root: Path) -> list[dict[str, Any]]:
    """Walk repo_root, extract function records from every supported source file.

    Output records are dict-shaped (not yet FunctionFact) — analyze.py adds
    similarity and AI-ratio fields after this call.
    """
    items: list[dict[str, Any]] = []
    for f in repo_root.rglob("*"):
        if not f.is_file():
            continue
        if any(seg in SKIP_SEGMENTS for seg in f.parts):
            continue
        if _is_test_file(f):
            continue
        lang = _detect_language(f)
        if lang is None:
            continue
        if lang == "python":
            items.extend(_list_python_functions(f, repo_root))
        else:
            items.extend(_list_functions_via_treesitter(f, repo_root, lang))
    return items
