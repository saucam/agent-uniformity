"""Pydantic schemas for the Code Uniformity benchmark output."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Language = Literal["python", "typescript", "javascript", "go", "rust", "multilingual"]
AIBucket = Literal["low", "mid", "high"]


class TaskInput(BaseModel):
    """Locked-SHA repo identifier."""

    repo: str = Field(..., description="Short slug, e.g. 'aider-ai/aider'.")
    repo_url: str
    base_sha: str = Field(..., description="git SHA at clone time. Locks reproducibility.")
    base_tag: str = Field(default="", description="`git describe --tags --always` for the SHA.")
    primary_language: Language
    secondary_languages: list[Language] = Field(default_factory=list)
    is_multilingual: bool = False


class GroundTruth(BaseModel):
    """Sampling metadata."""

    expected_ai_bucket: AIBucket
    expected_ai_ratio_at_discovery: float = Field(..., ge=0.0, le=1.0)
    discovered_at: str = Field(..., description="ISO timestamp of discovery audit.")
    selection_signal: Literal["stars", "recency", "anchor"] = Field(...)


class Task(BaseModel):
    task_id: str
    task_input: TaskInput
    ground_truth: GroundTruth


class FunctionFact(BaseModel):
    """Per-function metrics."""

    file: str
    name: str
    language: Language
    line_start: int
    line_end: int
    body_chars: int
    ai_ratio: float = Field(..., ge=0.0, le=1.0)

    # Axis 1
    mean_topk_sim: float
    top1_sim: float
    siblings_above_threshold: int

    # Axis 2
    same_file_topk_sim: float
    cross_file_topk_sim: float

    # Axis 8 (Python only — None for non-Python)
    cyclomatic_complexity: float | None = None
    comment_density: float | None = None


class DryPair(BaseModel):
    """One DRY-cluster candidate (function pair above threshold)."""

    src: str
    src_lang: Language | None = None
    hit_file: str
    hit_lang: Language | None = None
    score: float


class RepoOutput(BaseModel):
    """Per-repo analysis output. The unit written to runs/<id>/<task_id>.json."""

    repo: str
    base_sha: str
    methodology_version: str = "0.1.0"
    agent_uniformity_version: str
    semble_version: str
    language_breakdown: dict[Language, int] = Field(default_factory=dict)
    repo_ai_ratio_observed: float = Field(..., ge=0.0, le=1.0)
    function_count: int
    dry_thresholds_used: dict[Language, float] = Field(default_factory=dict)
    functions: list[FunctionFact]
    dry_pairs: list[DryPair] = Field(default_factory=list)
    popularity: dict[str, float] = Field(default_factory=dict)


class TaskResult(BaseModel):
    """Wraps RepoOutput with the Task it ran for; what gets written to disk."""

    task_id: str
    task_input: TaskInput
    ground_truth: GroundTruth
    output: RepoOutput
    latency_ms: int | None = None
    errors: list[dict] = Field(default_factory=list)
