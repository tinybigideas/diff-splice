"""Integration tests for AST-aware crossover through the evaluation harness."""

from __future__ import annotations

import json
from pathlib import Path

from diff_splice.cli import main
from diff_splice.crossover import crossover_diffs
from diff_splice.evaluate import EvalConfig
from diff_splice.gitops import merge_file_text
from diff_splice.parser import parse_diff_file
from diff_splice.resolver import build_resolver
from tests.helpers import (
    CALIBRATION_PIPELINE,
    FEATURE_PIPELINE,
    make_parent_diff,
    write_base_project,
)
from tests.js_helpers import (
    BASE_CONFIDENCE,
    PARENT_A_CONFIDENCE,
    PARENT_A_SAME_SYMBOL,
    PARENT_B_CONFIDENCE,
    PARENT_B_SAME_SYMBOL,
    make_js_parent_diff,
    write_js_project,
)


def _js_config(repo: Path, base: str) -> EvalConfig:
    return EvalConfig(
        repo=repo,
        base=base,
        test_cmd="node test_confidence.js",
        metric_cmd="node metric.js",
        metric_direction="higher",
        timeout=30.0,
    )


def test_js_crossover_succeeds_when_three_way_merge_conflicts(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_js_project(repo)
    left = tmp_path / "parent-a.diff"
    right = tmp_path / "parent-b.diff"
    make_js_parent_diff(repo, PARENT_A_CONFIDENCE, left)
    make_js_parent_diff(repo, PARENT_B_CONFIDENCE, right)

    _merged, conflicts = merge_file_text(BASE_CONFIDENCE, PARENT_A_CONFIDENCE, PARENT_B_CONFIDENCE)
    assert conflicts >= 1

    blocked = crossover_diffs(
        _js_config(repo, base),
        [parse_diff_file(left), parse_diff_file(right)],
        strategy="three-way",
    )
    assert blocked.hybrid_eval is not None
    assert not blocked.hybrid_eval.eligible
    assert blocked.hybrid_eval.rejected_reason is not None
    assert "three-way merge left" in blocked.hybrid_eval.rejected_reason

    result = crossover_diffs(
        _js_config(repo, base),
        [parse_diff_file(left), parse_diff_file(right)],
        strategy="auto",
    )
    parent_metrics = [item.metric for item in result.parent_evals]
    assert parent_metrics[0] is not None and parent_metrics[1] is not None
    assert result.hybrid_eval is not None
    assert result.hybrid_eval.eligible
    assert result.hybrid_eval.metric is not None
    assert result.hybrid_eval.metric > parent_metrics[0]
    assert result.hybrid_eval.metric > parent_metrics[1]
    assert result.winner_label == "hybrid"
    assert result.splice is not None
    assert result.splice.strategy == "ast-splice"
    assert any(item["strategy"] == "ast-splice" for item in result.splice.resolutions)
    payload = result.as_dict()
    assert payload["strategy"] == "ast-splice"
    assert "raw * 1.25" in result.winner_patch
    assert "raw * 1.1" in result.winner_patch
    assert "function lift" in result.winner_patch
    assert "function dampen" in result.winner_patch


def test_cli_strategy_three_way_preserves_conflict_rejection(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_js_project(repo)
    left = tmp_path / "parent-a.diff"
    right = tmp_path / "parent-b.diff"
    make_js_parent_diff(repo, PARENT_A_CONFIDENCE, left)
    make_js_parent_diff(repo, PARENT_B_CONFIDENCE, right)
    out = tmp_path / "out"
    code = main(
        [
            "crossover",
            "--repo",
            str(repo),
            "--base",
            base,
            "--test-cmd",
            "node test_confidence.js",
            "--metric-cmd",
            "node metric.js",
            "--strategy",
            "three-way",
            "--out",
            str(out),
            str(left),
            str(right),
        ]
    )
    assert code == 0
    payload = json.loads((out / "crossover.json").read_text(encoding="utf-8"))
    assert payload["hybrid"]["eligible"] is False
    assert payload["strategy"] == "three-way"
    assert payload["winner_label"] != "hybrid"


def test_same_symbol_collision_picks_best_passing_hybrid(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_js_project(repo)
    left = tmp_path / "parent-a.diff"
    right = tmp_path / "parent-b.diff"
    make_js_parent_diff(repo, PARENT_A_SAME_SYMBOL, left)
    make_js_parent_diff(repo, PARENT_B_SAME_SYMBOL, right)
    result = crossover_diffs(
        _js_config(repo, base),
        [parse_diff_file(left), parse_diff_file(right)],
        strategy="auto",
    )
    assert result.hybrid_eval is not None
    assert result.hybrid_eval.eligible
    assert result.hybrid_eval.metric is not None
    parent_metrics = [item.metric or 0.0 for item in result.parent_evals]
    assert result.hybrid_eval.metric >= max(parent_metrics)
    assert result.splice is not None
    assert result.splice.strategy == "ast-splice"
    # Parent A improves confidence; parent B improves calibrate. The winning
    # hybrid should keep A's confidence and B's calibrate when both candidates run.
    assert "raw * 1.4" in result.winner_patch
    assert "raw * 1.1" in result.winner_patch
    assert result.hybrid_candidates


def test_python_existing_disjoint_crossover_still_uses_three_way(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_base_project(repo)
    left = tmp_path / "feature.diff"
    right = tmp_path / "calibration.diff"
    make_parent_diff(repo, FEATURE_PIPELINE, left)
    make_parent_diff(repo, CALIBRATION_PIPELINE, right)
    result = crossover_diffs(
        EvalConfig(
            repo=repo,
            base=base,
            test_cmd="python3 test_pipeline.py",
            metric_cmd="python3 metric.py",
            metric_direction="higher",
            timeout=30.0,
        ),
        [parse_diff_file(left), parse_diff_file(right)],
    )
    assert result.hybrid_eval is not None
    assert result.hybrid_eval.eligible
    assert result.hybrid_eval.metric == 15.0
    assert result.splice is not None
    assert result.splice.strategy == "three-way"


def test_fail_conflict_strategy_does_not_ast_fallback(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_js_project(repo)
    left = tmp_path / "parent-a.diff"
    right = tmp_path / "parent-b.diff"
    make_js_parent_diff(repo, PARENT_A_CONFIDENCE, left)
    make_js_parent_diff(repo, PARENT_B_CONFIDENCE, right)
    result = crossover_diffs(
        _js_config(repo, base),
        [parse_diff_file(left), parse_diff_file(right)],
        resolver=build_resolver("deterministic", strategy="fail"),
        strategy="auto",
    )
    assert result.hybrid_eval is not None
    assert not result.hybrid_eval.eligible
