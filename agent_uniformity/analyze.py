"""Per-repo analysis: extract → blame → similarity → metrics + evaluator scoring."""

from __future__ import annotations

import hashlib
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from agent_uniformity import __version__ as _av
from agent_uniformity.blame import blame_ai_lines, collect_ai_commits
from agent_uniformity.extract import _detect_language, list_functions
from agent_uniformity.schema import DryPair, FunctionFact, Language, RepoOutput

DEFAULT_DRY_THRESHOLD: float = 0.012
DEFAULT_TOPK: int = 10


# ---------------------------------------------------------------------------
# Per-repo analyze: extract, blame, similarity, metrics
# ---------------------------------------------------------------------------

def analyze_repo(
    repo: Path,
    repo_slug: str,
    base_sha: str,
    per_language_thresholds: dict[Language, float] | None = None,
    topk: int = DEFAULT_TOPK,
) -> RepoOutput:
    """Run the full per-repo pipeline. Returns a RepoOutput.

    Args:
        repo: filesystem path to the cloned repo (already at the right SHA)
        repo_slug: short owner/name slug, e.g. "Aider-AI/aider"
        base_sha: SHA the repo is checked out at (recorded in output)
        per_language_thresholds: {language: float} similarity threshold for DRY-pair
            inclusion. Defaults to DEFAULT_DRY_THRESHOLD for any missing language.
        topk: number of nearest-sibling chunks to fetch per function via semble.
    """
    from semble import SembleIndex
    import semble as _semble

    thresholds = per_language_thresholds or {}
    semble_version = getattr(_semble, "__version__", "unknown")

    idx = SembleIndex.from_path(str(repo))

    funcs = list_functions(repo)
    if not funcs:
        return RepoOutput(
            repo=repo_slug, base_sha=base_sha,
            agent_uniformity_version=_av,
            semble_version=semble_version,
            language_breakdown={},
            repo_ai_ratio_observed=0.0,
            function_count=0,
            dry_thresholds_used=thresholds,
            functions=[], dry_pairs=[],
        )

    # AI-commit set + per-file blame
    ai_hashes = collect_ai_commits(repo)
    blame_cache: dict[str, dict[int, bool]] = {}
    for file_rel in sorted({f["file"] for f in funcs}):
        blame_cache[file_rel] = blame_ai_lines(file_rel, repo, ai_hashes)

    facts: list[FunctionFact] = []
    ai_total_lines = 0
    total_lines = 0
    for f in funcs:
        bmap = blame_cache.get(f["file"], {})
        line_range = list(range(f["line_start"], f["line_end"] + 1))
        ai_lines = sum(1 for ln in line_range if bmap.get(ln, False))
        ratio = ai_lines / max(len(line_range), 1)
        ai_total_lines += ai_lines
        total_lines += len(line_range)

        try:
            hits = idx.search(f["body"][:1500], top_k=topk + 5)
        except Exception:
            hits = []

        sibling_scores: list[tuple[float, str, int, int]] = []
        for h in hits:
            hf = h.chunk.file_path or ""
            hs = h.chunk.start_line
            he = h.chunk.end_line
            same_file = (
                hf.endswith(f["file"]) or f["file"].endswith(hf) or hf == f["file"]
            )
            if same_file and not (he < f["line_start"] or hs > f["line_end"]):
                continue
            sibling_scores.append((float(h.score), hf, hs, he))
            if len(sibling_scores) >= topk:
                break

        if sibling_scores:
            mean_topk = sum(s for s, *_ in sibling_scores) / len(sibling_scores)
            top1 = max(s for s, *_ in sibling_scores)
        else:
            mean_topk, top1 = 0.0, 0.0

        same_file_scores = [
            s for (s, hf, *_) in sibling_scores
            if hf.endswith(f["file"]) or f["file"].endswith(hf) or hf == f["file"]
        ]
        cross_file_scores = [
            s for (s, hf, *_) in sibling_scores
            if not (hf.endswith(f["file"]) or f["file"].endswith(hf) or hf == f["file"])
        ]

        same_avg = (
            sum(same_file_scores) / len(same_file_scores) if same_file_scores else 0.0
        )
        cross_avg = (
            sum(cross_file_scores) / len(cross_file_scores) if cross_file_scores else 0.0
        )

        language: Language = f["language"]
        threshold = thresholds.get(language, DEFAULT_DRY_THRESHOLD)
        siblings_above = sum(1 for s, *_ in sibling_scores if s >= threshold)

        facts.append(FunctionFact(
            file=f["file"], name=f["name"], language=language,
            line_start=f["line_start"], line_end=f["line_end"],
            body_chars=len(f["body"]),
            ai_ratio=ratio,
            mean_topk_sim=mean_topk, top1_sim=top1,
            siblings_above_threshold=siblings_above,
            same_file_topk_sim=same_avg, cross_file_topk_sim=cross_avg,
            cyclomatic_complexity=f.get("cyclomatic_complexity"),
            comment_density=f.get("comment_density"),
        ))

    repo_ai = ai_total_lines / max(total_lines, 1)

    # DRY-cluster pairs (one global pass)
    pairs: list[DryPair] = []
    seen: set[tuple[str, str]] = set()
    for fact in facts:
        try:
            hits = idx.search(
                "\n".join([fact.file, fact.name]),
                top_k=topk + 5,
            )
        except Exception:
            continue
        for h in hits:
            hf = h.chunk.file_path or ""
            hs = h.chunk.start_line
            he = h.chunk.end_line
            same = (
                hf.endswith(fact.file) or fact.file.endswith(hf) or hf == fact.file
            )
            if same and not (he < fact.line_start or hs > fact.line_end):
                continue
            hit_lang = _guess_lang(hf) or fact.language
            threshold = thresholds.get(hit_lang, DEFAULT_DRY_THRESHOLD)
            if float(h.score) < threshold:
                continue
            key = tuple(sorted([
                f"{fact.file}:{fact.line_start}-{fact.line_end}:{fact.name}",
                f"{hf}:{hs}-{he}",
            ]))
            if key in seen:
                continue
            seen.add(key)
            pairs.append(DryPair(
                src=f"{fact.file}:{fact.name}",
                src_lang=fact.language,
                hit_file=hf,
                hit_lang=hit_lang,
                score=round(float(h.score), 5),
            ))
    pairs.sort(key=lambda p: -p.score)

    language_breakdown: dict[Language, int] = defaultdict(int)
    for fact in facts:
        language_breakdown[fact.language] += 1

    return RepoOutput(
        repo=repo_slug, base_sha=base_sha,
        agent_uniformity_version=_av,
        semble_version=semble_version,
        language_breakdown=dict(language_breakdown),
        repo_ai_ratio_observed=repo_ai,
        function_count=len(facts),
        dry_thresholds_used=thresholds,
        functions=facts,
        dry_pairs=pairs,
    )


def _guess_lang(path: str) -> Language | None:
    if not path:
        return None
    return _detect_language(Path(path))


# ---------------------------------------------------------------------------
# Evaluators — compute aggregate metrics from a RepoOutput.
# ---------------------------------------------------------------------------

def _mean(xs: list[float]) -> float:
    return statistics.fmean(xs) if xs else 0.0


def _percentile(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    k = max(0, min(len(s) - 1, int(round((p / 100.0) * (len(s) - 1)))))
    return s[k]


def score_uniformity(out: RepoOutput) -> dict[str, Any]:
    """Axis 1 — pattern uniformity at repo level."""
    facts = out.functions
    if not facts:
        return {"repo_uniformity_index": 0.0, "function_count": 0}
    topk_sims = [f.mean_topk_sim for f in facts]
    top1_sims = [f.top1_sim for f in facts]
    return {
        "repo_uniformity_index": _mean(topk_sims),
        "mean_top1_sim": _mean(top1_sims),
        "pattern_cluster_density": (len(out.dry_pairs) / len(facts)) if facts else 0.0,
        "p10_topk_sim": _percentile(topk_sims, 10),
        "p50_topk_sim": _percentile(topk_sims, 50),
        "p90_topk_sim": _percentile(topk_sims, 90),
        "function_count": len(facts),
    }


def score_cohesion_coupling(out: RepoOutput) -> dict[str, Any]:
    """Axis 2 — same-file vs cross-file similarity."""
    facts = out.functions
    if not facts:
        return {
            "same_file_cohesion": 0.0, "cross_file_coupling": 0.0,
            "cohesion_coupling_ratio": 0.0,
        }
    same_vals = [f.same_file_topk_sim for f in facts if f.same_file_topk_sim > 0]
    cross_vals = [f.cross_file_topk_sim for f in facts if f.cross_file_topk_sim > 0]
    same_avg = _mean(same_vals)
    cross_avg = _mean(cross_vals)
    ratio = (same_avg / cross_avg) if cross_avg > 0 else 0.0
    return {
        "same_file_cohesion": same_avg,
        "cross_file_coupling": cross_avg,
        "cohesion_coupling_ratio": ratio,
    }


def score_isolation(out: RepoOutput) -> dict[str, Any]:
    """Axis 3 — hand-curation / isolation rate."""
    facts = out.functions
    if not facts:
        return {"isolation_rate": 0.0, "p1_threshold": 0.0, "most_isolated_top10": []}
    sims = sorted(f.mean_topk_sim for f in facts)
    idx = max(0, min(len(sims) - 1, int(round(0.01 * (len(sims) - 1)))))
    p1 = sims[idx]
    below = [f for f in facts if f.mean_topk_sim <= p1]
    rate = len(below) / len(facts)
    ranked = sorted(facts, key=lambda f: f.mean_topk_sim)
    top10 = [
        {
            "file": f.file, "name": f.name,
            "sim": f.mean_topk_sim, "ai_ratio": f.ai_ratio,
            "language": f.language,
        }
        for f in ranked[:10]
    ]
    return {
        "isolation_rate": rate,
        "p1_threshold": p1,
        "most_isolated_top10": top10,
    }


def score_ai_correlation(out: RepoOutput) -> dict[str, Any]:
    """Axis 4 — AI authorship correlation with structural metrics."""
    facts = out.functions
    if not facts:
        return {
            "ai_ratio": 0.0, "high_ai_count": 0, "low_ai_count": 0,
            "ai_uniformity_gap": 0.0,
            "high_ai_mean_topk_sim": 0.0, "low_ai_mean_topk_sim": 0.0,
            "ai_cluster_contribution": 0.0,
            "high_ai_isolation_rate": 0.0, "low_ai_isolation_rate": 0.0,
        }
    ai_ratio = out.repo_ai_ratio_observed
    high_ai = [f for f in facts if f.ai_ratio >= 0.7]
    low_ai = [f for f in facts if f.ai_ratio <= 0.1]
    all_sims = sorted(f.mean_topk_sim for f in facts)
    if all_sims:
        bot_idx = max(0, int(round(0.10 * (len(all_sims) - 1))))
        iso_threshold = all_sims[bot_idx]
    else:
        iso_threshold = 0.0
    high_mean = _mean([f.mean_topk_sim for f in high_ai])
    low_mean = _mean([f.mean_topk_sim for f in low_ai])
    high_iso_rate = (
        sum(1 for f in high_ai if f.mean_topk_sim <= iso_threshold) / len(high_ai)
        if high_ai else 0.0
    )
    low_iso_rate = (
        sum(1 for f in low_ai if f.mean_topk_sim <= iso_threshold) / len(low_ai)
        if low_ai else 0.0
    )
    high_keys = {f"{f.file}:{f.name}" for f in high_ai}
    if out.dry_pairs:
        from_high = sum(1 for p in out.dry_pairs if p.src in high_keys)
        cluster_contrib = from_high / len(out.dry_pairs)
    else:
        cluster_contrib = 0.0
    return {
        "ai_ratio": ai_ratio,
        "high_ai_count": len(high_ai),
        "low_ai_count": len(low_ai),
        "ai_uniformity_gap": high_mean - low_mean,
        "high_ai_mean_topk_sim": high_mean,
        "low_ai_mean_topk_sim": low_mean,
        "ai_cluster_contribution": cluster_contrib,
        "high_ai_isolation_rate": high_iso_rate,
        "low_ai_isolation_rate": low_iso_rate,
    }


def score_cross_language(out: RepoOutput) -> dict[str, Any]:
    """Axis 5 — cross-language semantic mirroring (multilingual repos only)."""
    pairs = out.dry_pairs
    cross = [
        p for p in pairs
        if p.src_lang and p.hit_lang and p.src_lang != p.hit_lang
    ]
    scores = [p.score for p in cross]
    cross_sorted = sorted(cross, key=lambda p: -p.score)[:10]
    return {
        "cross_lang_pair_count": len(cross),
        "cross_lang_pair_score": _mean(scores),
        "cross_lang_top10": [p.model_dump() for p in cross_sorted],
    }


def score_quality_proxies(out: RepoOutput) -> dict[str, Any]:
    """Axis 8 — quality / readability proxies."""
    import math
    facts = out.functions
    result: dict[str, Any] = {}
    if facts:
        sizes = [(f.line_end - f.line_start + 1) for f in facts]
        sizes.sort()
        chars = [f.body_chars for f in facts]
        result["lines_per_function_mean"] = _mean([float(s) for s in sizes])
        result["lines_per_function_median"] = float(sizes[len(sizes) // 2])
        p90_idx = max(0, int(round(0.9 * (len(sizes) - 1))))
        result["lines_per_function_p90"] = float(sizes[p90_idx])
        result["body_chars_per_function_mean"] = _mean([float(c) for c in chars])
        cc_vals = [
            f.cyclomatic_complexity for f in facts
            if f.cyclomatic_complexity is not None
        ]
        result["cc_mean_python"] = _mean(cc_vals) if cc_vals else None
        cd_vals = [
            f.comment_density for f in facts if f.comment_density is not None
        ]
        result["comment_density_mean"] = _mean(cd_vals) if cd_vals else None
    else:
        result.update({
            "lines_per_function_mean": 0.0,
            "lines_per_function_median": 0.0,
            "lines_per_function_p90": 0.0,
            "body_chars_per_function_mean": 0.0,
            "cc_mean_python": None,
            "comment_density_mean": None,
        })
    pop = out.popularity or {}
    result["popularity_log"] = {
        "log_stars": math.log(float(pop.get("stars", 0) or 0) + 1.0),
        "log_issues_open": math.log(float(pop.get("issues_open", 0) or 0) + 1.0),
    }
    return result


def score_all(out: RepoOutput) -> dict[str, Any]:
    """Run all six evaluators on a RepoOutput."""
    return {
        "uniformity": score_uniformity(out),
        "cohesion_coupling": score_cohesion_coupling(out),
        "isolation": score_isolation(out),
        "ai_correlation": score_ai_correlation(out),
        "cross_language": score_cross_language(out),
        "quality_proxies": score_quality_proxies(out),
    }
