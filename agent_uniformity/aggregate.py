"""Aggregate per-repo TaskResult JSONs into summary CSVs + hypothesis-test JSON."""

from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path
from typing import Any

LANGUAGES = ("python", "typescript", "javascript", "go", "rust")


def _mean(xs: list[float]) -> float:
    return statistics.fmean(xs) if xs else 0.0


def _median(xs: list[float]) -> float:
    return statistics.median(xs) if xs else 0.0


def _bootstrap_ci(xs: list[float], iters: int = 1000, seed: int = 0) -> tuple[float, float]:
    if not xs:
        return 0.0, 0.0
    import random
    rng = random.Random(seed)
    means: list[float] = []
    n = len(xs)
    for _ in range(iters):
        sample = [xs[rng.randrange(n)] for _ in range(n)]
        means.append(_mean(sample))
    means.sort()
    return means[int(0.025 * iters)], means[int(0.975 * iters)]


def _load_results(input_dir: Path) -> list[dict[str, Any]]:
    """Load every TaskResult JSON in input_dir, skip .tmp / corrupt."""
    out: list[dict[str, Any]] = []
    for p in sorted(input_dir.glob("*.json")):
        if p.name.startswith("."):
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        out.append(data)
    return out


def _flat_row(tr: dict[str, Any]) -> dict[str, Any]:
    """Build one CSV row per repo."""
    ti = tr.get("task_input", {})
    gt = tr.get("ground_truth", {})
    output = tr.get("output", {})
    s = tr.get("scores", {}) or {}
    uni = s.get("uniformity") or {}
    coh = s.get("cohesion_coupling") or {}
    iso = s.get("isolation") or {}
    aic = s.get("ai_correlation") or {}
    xlang = s.get("cross_language") or {}
    qp = s.get("quality_proxies") or {}
    pop = qp.get("popularity_log") or {}
    return {
        "repo": ti.get("repo"),
        "lang": ti.get("primary_language"),
        "is_multilingual": ti.get("is_multilingual"),
        "ai_bucket": gt.get("expected_ai_bucket"),
        "selection": gt.get("selection_signal"),
        "ai_ratio_disc": gt.get("expected_ai_ratio_at_discovery"),
        "ai_ratio_obs": output.get("repo_ai_ratio_observed"),
        "function_count": output.get("function_count"),
        # Axis 1
        "repo_uniformity_index": uni.get("repo_uniformity_index"),
        "mean_top1_sim": uni.get("mean_top1_sim"),
        "pattern_cluster_density": uni.get("pattern_cluster_density"),
        "p10_topk": uni.get("p10_topk_sim"),
        "p50_topk": uni.get("p50_topk_sim"),
        "p90_topk": uni.get("p90_topk_sim"),
        # Axis 2
        "same_file_cohesion": coh.get("same_file_cohesion"),
        "cross_file_coupling": coh.get("cross_file_coupling"),
        "cohesion_coupling_ratio": coh.get("cohesion_coupling_ratio"),
        # Axis 3
        "isolation_rate": iso.get("isolation_rate"),
        # Axis 4
        "ai_uniformity_gap": aic.get("ai_uniformity_gap"),
        "high_ai_count": aic.get("high_ai_count"),
        "low_ai_count": aic.get("low_ai_count"),
        "high_ai_mean_topk_sim": aic.get("high_ai_mean_topk_sim"),
        "low_ai_mean_topk_sim": aic.get("low_ai_mean_topk_sim"),
        "ai_cluster_contribution": aic.get("ai_cluster_contribution"),
        "high_ai_isolation_rate": aic.get("high_ai_isolation_rate"),
        "low_ai_isolation_rate": aic.get("low_ai_isolation_rate"),
        # Axis 5
        "cross_lang_pair_count": xlang.get("cross_lang_pair_count"),
        "cross_lang_pair_score": xlang.get("cross_lang_pair_score"),
        # Axis 8
        "lines_per_function_mean": qp.get("lines_per_function_mean"),
        "lines_per_function_median": qp.get("lines_per_function_median"),
        "cc_mean_python": qp.get("cc_mean_python"),
        "comment_density_mean": qp.get("comment_density_mean"),
        "log_stars": pop.get("log_stars"),
    }


def _by_language(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for lang in LANGUAGES:
        subset = [r for r in rows if r["lang"] == lang]
        if not subset:
            continue
        gaps = [r["ai_uniformity_gap"] for r in subset if r["ai_uniformity_gap"] is not None]
        unis = [r["repo_uniformity_index"] for r in subset if r["repo_uniformity_index"] is not None]
        densities = [
            r["pattern_cluster_density"] for r in subset
            if r["pattern_cluster_density"] is not None
        ]
        cc = [r["cc_mean_python"] for r in subset if r["cc_mean_python"] is not None]
        out.append({
            "language": lang,
            "n_repos": len(subset),
            "language_uniformity_index_mean": _mean(unis),
            "language_uniformity_index_median": _median(unis),
            "language_ai_gap_mean": _mean(gaps),
            "language_ai_gap_median": _median(gaps),
            "pattern_cluster_density_mean": _mean(densities),
            "cc_mean_python": _mean(cc) if cc else None,
        })
    return out


def _by_bucket(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for bucket in ("low", "mid", "high"):
        subset = [r for r in rows if r["ai_bucket"] == bucket]
        if not subset:
            continue
        unis = [r["repo_uniformity_index"] for r in subset if r["repo_uniformity_index"] is not None]
        gaps = [r["ai_uniformity_gap"] for r in subset if r["ai_uniformity_gap"] is not None]
        densities = [
            r["pattern_cluster_density"] for r in subset
            if r["pattern_cluster_density"] is not None
        ]
        out.append({
            "bucket": bucket,
            "n_repos": len(subset),
            "uniformity_index_mean": _mean(unis),
            "ai_gap_mean": _mean(gaps),
            "pattern_cluster_density_mean": _mean(densities),
        })
    return out


def _hypothesis_tests(rows: list[dict[str, Any]]) -> dict[str, Any]:
    gaps = [r["ai_uniformity_gap"] for r in rows if r["ai_uniformity_gap"] is not None]
    h1_lo, h1_hi = _bootstrap_ci(gaps)
    h1 = {
        "hypothesis": "AI-authored functions are more uniform than human-authored within the same repo",
        "n_repos": len(gaps),
        "mean_gap": _mean(gaps),
        "median_gap": _median(gaps),
        "ci95": [h1_lo, h1_hi],
        "directional_match": _mean(gaps) > 0,
    }

    pairs = [
        (r["ai_ratio_obs"] or 0.0, r["ai_uniformity_gap"])
        for r in rows
        if r["ai_uniformity_gap"] is not None
    ]
    if len(pairs) > 2:
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        mx, my = _mean(xs), _mean(ys)
        num = sum((x - mx) * (y - my) for x, y in pairs)
        den = (
            sum((x - mx) ** 2 for x in xs) ** 0.5
            * sum((y - my) ** 2 for y in ys) ** 0.5
        )
        r_val = (num / den) if den else 0.0
    else:
        r_val = 0.0
    h2 = {
        "hypothesis": "AI-vs-human gap grows with repo AI authorship ratio",
        "pearson_r": r_val,
        "directional_match": r_val > 0,
        "n_pairs": len(pairs),
    }

    high_d = [
        r["pattern_cluster_density"] for r in rows
        if r["ai_bucket"] == "high" and r["pattern_cluster_density"] is not None
    ]
    low_d = [
        r["pattern_cluster_density"] for r in rows
        if r["ai_bucket"] == "low" and r["pattern_cluster_density"] is not None
    ]
    h3 = {
        "hypothesis": "DRY-cluster density higher in AI-heavy repos",
        "high_ai_mean_density": _mean(high_d),
        "low_ai_mean_density": _mean(low_d),
        "directional_match": _mean(high_d) > _mean(low_d),
    }

    h6 = {
        "hypothesis": "AI uniformity gap varies across languages",
        "language_means": {
            lang: _mean([
                r["ai_uniformity_gap"] for r in rows
                if r["lang"] == lang and r["ai_uniformity_gap"] is not None
            ])
            for lang in LANGUAGES
        },
    }

    return {
        "H1": h1, "H2": h2, "H3": h3,
        "H4": {
            "hypothesis": "Most-isolated functions in AI-heavy repos are disproportionately human",
            "note": "Run agent-uniformity deep <run_dir> to compute H4.",
        },
        "H5": {
            "hypothesis": "AI code has lower cyclomatic complexity per function",
            "note": "Run agent-uniformity deep <run_dir> to compute H5.",
        },
        "H6": h6,
    }


def _most_isolated(results: list[dict[str, Any]], top_n: int = 50) -> list[dict[str, Any]]:
    pool: list[tuple[float, dict[str, Any]]] = []
    for r in results:
        scores = r.get("scores", {}) or {}
        iso = scores.get("isolation") or {}
        for fn in iso.get("most_isolated_top10", []):
            pool.append((float(fn.get("sim", 0.0)), {
                "repo": (r.get("task_input") or {}).get("repo"),
                "lang": (r.get("task_input") or {}).get("primary_language"),
                "ai_bucket": (r.get("ground_truth") or {}).get("expected_ai_bucket"),
                **fn,
            }))
    pool.sort(key=lambda x: x[0])
    return [p[1] for p in pool[:top_n]]


def _dry_pairs_top(results: list[dict[str, Any]], top_n: int = 100) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in results:
        out_payload = r.get("output", {}) or {}
        for pair in (out_payload.get("dry_pairs") or [])[:200]:
            out.append({
                "repo": (r.get("task_input") or {}).get("repo"),
                "lang": (r.get("task_input") or {}).get("primary_language"),
                "src": pair.get("src"),
                "src_lang": pair.get("src_lang"),
                "hit_file": pair.get("hit_file"),
                "hit_lang": pair.get("hit_lang"),
                "score": pair.get("score"),
                "cross_language": (
                    pair.get("src_lang") != pair.get("hit_lang")
                    if pair.get("src_lang") and pair.get("hit_lang") else False
                ),
            })
    out.sort(key=lambda p: -float(p.get("score", 0)))
    return out[:top_n]


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    keys: list[str] = []
    for r in rows:
        for k in r.keys():
            if k not in keys:
                keys.append(k)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in keys})


def aggregate(input_dir: Path, output_dir: Path | None = None) -> Path:
    """Aggregate per-task JSONs in input_dir → output_dir/{summary,by_language,...}.csv.

    Returns the output_dir path.
    """
    if output_dir is None:
        output_dir = input_dir / "analysis"
    output_dir.mkdir(parents=True, exist_ok=True)

    results = _load_results(input_dir)
    rows = [_flat_row(r) for r in results]

    _write_csv(output_dir / "summary.csv", rows)
    _write_csv(output_dir / "by_language.csv", _by_language(rows))
    _write_csv(output_dir / "by_bucket.csv", _by_bucket(rows))
    _write_csv(output_dir / "most_isolated.csv", _most_isolated(results))
    _write_csv(output_dir / "dry_pairs_top.csv", _dry_pairs_top(results))

    hyps = _hypothesis_tests(rows)
    (output_dir / "hypotheses.json").write_text(json.dumps(hyps, indent=2))

    return output_dir
