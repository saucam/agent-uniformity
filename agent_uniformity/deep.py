"""H4 + H5 deep-pass analyses against the per-task TaskResult JSONs."""

from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path
from typing import Any


def _mean(xs: list[float]) -> float:
    return statistics.fmean(xs) if xs else 0.0


def _h4(results: list[dict[str, Any]]) -> tuple[list[dict], dict]:
    """Within high-AI repos, are isolated functions disproportionately human?"""
    rows: list[dict] = []
    surplus_values: list[float] = []
    for tr in results:
        ti = tr.get("task_input", {})
        out = tr.get("output", {}) or {}
        funcs = out.get("functions") or []
        repo_ai = float(out.get("repo_ai_ratio_observed") or 0.0)
        if not funcs or repo_ai < 0.5 or len(funcs) < 50:
            continue

        ai_at_function_level = [f for f in funcs if (f.get("ai_ratio") or 0) >= 0.7]
        repo_ai_fn_rate = len(ai_at_function_level) / len(funcs)

        sorted_funcs = sorted(funcs, key=lambda f: f.get("mean_topk_sim", 0.0))
        cutoff = max(1, len(sorted_funcs) // 10)
        isolated = sorted_funcs[:cutoff]
        isolated_ai = [f for f in isolated if (f.get("ai_ratio") or 0) >= 0.7]
        isolated_ai_fn_rate = len(isolated_ai) / len(isolated)

        surplus = isolated_ai_fn_rate - repo_ai_fn_rate
        surplus_values.append(surplus)
        rows.append({
            "repo": ti.get("repo"),
            "lang": ti.get("primary_language"),
            "repo_ai_ratio_obs": round(repo_ai, 3),
            "n_functions": len(funcs),
            "repo_ai_fn_rate": round(repo_ai_fn_rate, 3),
            "isolated_n": len(isolated),
            "isolated_ai_fn_rate": round(isolated_ai_fn_rate, 3),
            "ai_surplus_in_isolated": round(surplus, 3),
            "human_surplus_signal": (
                "yes" if surplus < -0.10
                else ("no" if surplus > 0.10 else "neutral")
            ),
        })

    summary = {
        "hypothesis": (
            "Most-isolated functions in AI-heavy repos are disproportionately human-authored. "
            "Test: in repos with observed AI ratio >= 0.5 and >=50 functions, compare "
            "AI-fn-rate in bottom-10% isolated functions vs the repo's overall AI-fn-rate. "
            "Negative surplus = humans over-represented in the isolated tail."
        ),
        "n_repos_high_ai": len(rows),
        "mean_ai_surplus_in_isolated": round(_mean(surplus_values), 3),
        "median_ai_surplus_in_isolated": (
            round(statistics.median(surplus_values), 3) if surplus_values else 0.0
        ),
        "n_repos_with_human_surplus_signal": sum(
            1 for r in rows if r["ai_surplus_in_isolated"] < -0.10
        ),
        "n_repos_with_neutral": sum(
            1 for r in rows if abs(r["ai_surplus_in_isolated"]) <= 0.10
        ),
        "n_repos_with_ai_surplus_signal": sum(
            1 for r in rows if r["ai_surplus_in_isolated"] > 0.10
        ),
        "directional_match": _mean(surplus_values) < 0,
    }
    return rows, summary


def _h5(results: list[dict[str, Any]]) -> tuple[list[dict], dict]:
    """Per Python repo: AI vs human cyclomatic complexity, binned by line-count."""
    rows: list[dict] = []
    bins = [(4, 10), (11, 20), (21, 50), (51, 10**9)]
    pool = {b: {"ai": [], "human": []} for b in bins}

    for tr in results:
        ti = tr.get("task_input", {})
        if ti.get("primary_language") != "python":
            continue
        out = tr.get("output", {}) or {}
        funcs = out.get("functions") or []
        if not funcs:
            continue
        ai_in_repo = [
            f for f in funcs
            if (f.get("ai_ratio") or 0) >= 0.7
            and f.get("language") == "python"
            and f.get("cyclomatic_complexity") is not None
        ]
        human_in_repo = [
            f for f in funcs
            if (f.get("ai_ratio") or 0) <= 0.1
            and f.get("language") == "python"
            and f.get("cyclomatic_complexity") is not None
        ]
        if not ai_in_repo or not human_in_repo:
            continue

        repo_row = {"repo": ti.get("repo"), "ai_n": len(ai_in_repo), "human_n": len(human_in_repo)}
        for lo, hi in bins:
            label = f"{lo}-{hi if hi < 10**9 else 'inf'}"
            ai_b = [
                f["cyclomatic_complexity"] for f in ai_in_repo
                if lo <= (f["line_end"] - f["line_start"] + 1) <= hi
            ]
            human_b = [
                f["cyclomatic_complexity"] for f in human_in_repo
                if lo <= (f["line_end"] - f["line_start"] + 1) <= hi
            ]
            repo_row[f"ai_cc_{label}"] = round(_mean(ai_b), 2) if ai_b else None
            repo_row[f"human_cc_{label}"] = round(_mean(human_b), 2) if human_b else None
            pool[(lo, hi)]["ai"].extend(ai_b)
            pool[(lo, hi)]["human"].extend(human_b)
        rows.append(repo_row)

    summary = {
        "hypothesis": (
            "Within Python repos, AI-authored functions have lower cyclomatic complexity "
            "than human functions of matched line-size."
        ),
        "n_repos": len(rows),
    }
    bin_summary: list[dict] = []
    matches = 0
    for (lo, hi), pools in pool.items():
        if not pools["ai"] or not pools["human"]:
            continue
        ai_mean = _mean(pools["ai"])
        h_mean = _mean(pools["human"])
        bin_summary.append({
            "bin": f"{lo}-{hi if hi < 10**9 else 'inf'}",
            "ai_n": len(pools["ai"]),
            "human_n": len(pools["human"]),
            "ai_mean_cc": round(ai_mean, 3),
            "human_mean_cc": round(h_mean, 3),
            "diff_ai_minus_human": round(ai_mean - h_mean, 3),
            "directional_match_in_bin": ai_mean < h_mean,
        })
        if ai_mean < h_mean:
            matches += 1
    summary["bin_summary"] = bin_summary
    summary["bins_with_directional_match"] = f"{matches}/{len(bin_summary)}"
    summary["directional_match"] = matches >= (len(bin_summary) / 2)
    return rows, summary


def _write_csv(path: Path, rows: list[dict]) -> None:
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


def deep_passes(input_dir: Path, analysis_dir: Path | None = None) -> Path:
    """Run H4 and H5 deep analyses; update analysis/hypotheses.json in place."""
    if analysis_dir is None:
        analysis_dir = input_dir / "analysis"
    analysis_dir.mkdir(parents=True, exist_ok=True)

    results: list[dict[str, Any]] = []
    for p in sorted(input_dir.glob("*.json")):
        if p.name.startswith("."):
            continue
        try:
            results.append(json.loads(p.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue

    h4_rows, h4_summary = _h4(results)
    _write_csv(analysis_dir / "H4_isolation_by_authorship.csv", h4_rows)

    h5_rows, h5_summary = _h5(results)
    _write_csv(analysis_dir / "H5_complexity_by_authorship.csv", h5_rows)

    hpath = analysis_dir / "hypotheses.json"
    hyp = json.loads(hpath.read_text()) if hpath.exists() else {}
    hyp["H4"] = h4_summary
    hyp["H5"] = h5_summary
    hpath.write_text(json.dumps(hyp, indent=2))
    return analysis_dir
