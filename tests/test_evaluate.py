"""Metric parsing and protect helpers."""

from __future__ import annotations

from diff_splice.evaluate import parse_metric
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
