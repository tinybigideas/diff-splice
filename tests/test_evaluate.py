"""Metric parsing and protect helpers."""

from __future__ import annotations

import os
from pathlib import Path

from diff_splice.evaluate import _run_cmd, parse_metric
from diff_splice.protect import path_is_protected, touched_protected_paths


def test_parse_metric_plain_and_json() -> None:
    assert parse_metric("score=12.5\n") == 12.5
    assert parse_metric('{"metric": 3}') == 3.0
    assert parse_metric('{"loss": 0.25}', key="loss") == 0.25
    assert parse_metric("7") == 7.0


def test_protect_prefix() -> None:
    assert path_is_protected("secret/key.txt", ["secret"])
    assert not path_is_protected("src/main.py", ["secret"])
    assert touched_protected_paths(["a.py", "FROZEN.txt"], ["FROZEN.txt"]) == ["FROZEN.txt"]


def test_sequential_score_sees_same_second_same_length_edit(tmp_path: Path) -> None:
    """A same-size rewrite in the same second must not score stale bytecode."""
    worktree = tmp_path / "candidate"
    worktree.mkdir()
    module = worktree / "candidate_mod.py"
    (worktree / "metric.py").write_text(
        "from candidate_mod import VALUE\nprint(VALUE)\n",
        encoding="utf-8",
    )

    version_one = "VALUE = 1\n"
    version_two = "VALUE = 2\n"
    assert len(version_one) == len(version_two)
    stamp = 1_704_067_200

    module.write_text(version_one, encoding="utf-8")
    os.utime(module, (stamp, stamp))
    first = _run_cmd("python3 metric.py", worktree, timeout=30.0)
    assert first.returncode == 0, first.stderr
    assert first.stdout.strip() == "1"

    module.write_text(version_two, encoding="utf-8")
    os.utime(module, (stamp, stamp))
    second = _run_cmd("python3 metric.py", worktree, timeout=30.0)
    assert second.returncode == 0, second.stderr
    assert second.stdout.strip() == "2"
