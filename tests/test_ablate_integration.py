"""Ablation prunes a noisy hunk and keeps the signal hunk."""

from __future__ import annotations

from pathlib import Path

from diff_splice.ablate import ablate_diff
from diff_splice.evaluate import EvalConfig
from diff_splice.parser import parse_diff_file
from tests.helpers import FEATURE_PLUS_NOISE, make_parent_diff, write_base_project


def test_leave_one_out_drops_noise_keeps_signal(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_base_project(repo)
    winner = tmp_path / "winner.diff"
    make_parent_diff(repo, FEATURE_PLUS_NOISE, winner)
    parsed = parse_diff_file(winner)
    assert parsed.hunks()

    config = EvalConfig(
        repo=repo,
        base=base,
        test_cmd="python3 test_pipeline.py",
        metric_cmd="python3 metric.py",
        metric_direction="higher",
        timeout=30.0,
    )
    report = ablate_diff(config, parsed)
    assert report.baseline.eligible
    assert report.baseline.metric == 10.0
    assert report.minimal_eval.eligible
    assert report.minimal_eval.metric == 10.0
    assert len(report.contributions) >= 2
    assert report.dropped
    assert "return 10" in report.minimal_patch
    assert "dead-weight" not in report.minimal_patch
    markdown = report.render_markdown()
    assert "Ablation report" in markdown
    assert any(item.marginal == 0.0 for item in report.contributions)
    assert any((item.marginal or 0) > 0 for item in report.contributions)
