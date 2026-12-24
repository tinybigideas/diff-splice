"""Protected-file rejection and evolve tournament."""

from __future__ import annotations

from pathlib import Path

from diff_splice.cli import main
from diff_splice.evaluate import EvalConfig, evaluate_diff
from diff_splice.evolve import evolve_bank, load_diff_dir
from diff_splice.parser import parse_diff_file
from tests.helpers import (
    CALIBRATION_PIPELINE,
    FEATURE_PIPELINE,
    make_parent_diff,
    write_base_project,
)


def test_protected_file_rejection(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_base_project(repo)
    frozen = tmp_path / "frozen.diff"
    make_parent_diff(repo, "tampered\n", frozen, filename="FROZEN.txt")
    parsed = parse_diff_file(frozen)
    config = EvalConfig(
        repo=repo,
        base=base,
        test_cmd="python3 test_pipeline.py",
        metric_cmd="python3 metric.py",
        protect=("FROZEN.txt",),
        timeout=30.0,
    )
    result = evaluate_diff(
        config,
        parsed.raw,
        label="frozen",
        touched_paths=parsed.paths(),
    )
    assert not result.eligible
    assert result.rejected_reason is not None
    assert "protected" in result.rejected_reason


def test_evolve_bank_writes_stronger_hybrid(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_base_project(repo)
    bank = tmp_path / "small-gains"
    bank.mkdir()
    make_parent_diff(repo, FEATURE_PIPELINE, bank / "feature.diff")
    make_parent_diff(repo, CALIBRATION_PIPELINE, bank / "calibration.diff")
    config = EvalConfig(
        repo=repo,
        base=base,
        test_cmd="python3 test_pipeline.py",
        metric_cmd="python3 metric.py",
        metric_direction="higher",
        timeout=30.0,
    )
    result = evolve_bank(config, load_diff_dir(bank))
    assert result.winner_metric == 15.0
    assert result.winner_label.startswith("hybrid:")
    assert "return 10" in result.winner_patch
    assert "return 5" in result.winner_patch
    assert result.ledger["winner_metric"] == 15.0


def test_cli_inspect_and_protect(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    write_base_project(repo)
    left = tmp_path / "feature.diff"
    right = tmp_path / "calibration.diff"
    make_parent_diff(repo, FEATURE_PIPELINE, left)
    make_parent_diff(repo, CALIBRATION_PIPELINE, right)
    code = main(["inspect", str(left), str(right)])
    assert code == 0
