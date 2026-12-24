"""CLI coverage for crossover, ablate, and evolve."""

from __future__ import annotations

import json
from pathlib import Path

from diff_splice.cli import main
from tests.helpers import (
    CALIBRATION_PIPELINE,
    FEATURE_PIPELINE,
    FEATURE_PLUS_NOISE,
    make_parent_diff,
    write_base_project,
)


def test_cli_crossover_ablate_evolve(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_base_project(repo)
    feature = tmp_path / "feature.diff"
    calibration = tmp_path / "calibration.diff"
    noisy = tmp_path / "noisy.diff"
    make_parent_diff(repo, FEATURE_PIPELINE, feature)
    make_parent_diff(repo, CALIBRATION_PIPELINE, calibration)
    make_parent_diff(repo, FEATURE_PLUS_NOISE, noisy)

    cross_out = tmp_path / "cross"
    code = main(
        [
            "crossover",
            "--repo",
            str(repo),
            "--base",
            base,
            "--test-cmd",
            "python3 test_pipeline.py",
            "--metric-cmd",
            "python3 metric.py",
            "--metric-direction",
            "higher",
            "--out",
            str(cross_out),
            str(feature),
            str(calibration),
        ]
    )
    assert code == 0
    payload = json.loads((cross_out / "crossover.json").read_text(encoding="utf-8"))
    assert payload["winner_metric"] == 15.0
    winner = (cross_out / "winner.diff").read_text(encoding="utf-8")
    hybrid = tmp_path / "hybrid.diff"
    hybrid.write_text(winner, encoding="utf-8")

    ablate_out = tmp_path / "ablate"
    code = main(
        [
            "ablate",
            "--repo",
            str(repo),
            "--base",
            base,
            "--diff",
            str(noisy),
            "--test-cmd",
            "python3 test_pipeline.py",
            "--metric-cmd",
            "python3 metric.py",
            "--out",
            str(ablate_out),
        ]
    )
    assert code == 0
    minimal = (ablate_out / "minimal.diff").read_text(encoding="utf-8")
    assert "return 10" in minimal
    assert "dead-weight" not in minimal
    assert (ablate_out / "ablation.md").read_text(encoding="utf-8").startswith("# Ablation")

    bank = tmp_path / "bank"
    bank.mkdir()
    (bank / "feature.diff").write_text(feature.read_text(encoding="utf-8"), encoding="utf-8")
    (bank / "calibration.diff").write_text(
        calibration.read_text(encoding="utf-8"), encoding="utf-8"
    )
    evolve_out = tmp_path / "evolve"
    code = main(
        [
            "evolve",
            "--repo",
            str(repo),
            "--base",
            base,
            "--diffs-dir",
            str(bank),
            "--test-cmd",
            "python3 test_pipeline.py",
            "--metric-cmd",
            "python3 metric.py",
            "--out",
            str(evolve_out),
        ]
    )
    assert code == 0
    ledger = json.loads((evolve_out / "ledger.json").read_text(encoding="utf-8"))
    assert ledger["winner_metric"] == 15.0
