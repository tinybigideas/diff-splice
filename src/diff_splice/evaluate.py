"""Evaluate a candidate diff in an isolated git worktree."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from diff_splice.gitops import GitError, apply_patch, isolated_worktree
from diff_splice.protect import ProtectedPathError, assert_unprotected

MetricDirection = Literal["lower", "higher"]

_NUMBER = re.compile(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")


class EvaluationError(RuntimeError):
    """Raised when a metric command does not yield a usable number."""


@dataclass(frozen=True)
class EvalConfig:
    repo: Path
    base: str
    test_cmd: str
    metric_cmd: str
    metric_direction: MetricDirection = "higher"
    guard_cmd: str | None = None
    protect: tuple[str, ...] = ()
    timeout: float = 300.0
    metric_key: str | None = None


@dataclass
class EvalResult:
    label: str
    applied: bool
    tests_passed: bool
    guard_passed: bool
    metric: float | None
    rejected_reason: str | None = None
    test_output: str = ""
    metric_output: str = ""
    guard_output: str = ""

    @property
    def eligible(self) -> bool:
        return (
            self.applied
            and self.tests_passed
            and self.guard_passed
            and self.metric is not None
            and self.rejected_reason is None
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "label": self.label,
            "applied": self.applied,
            "tests_passed": self.tests_passed,
            "guard_passed": self.guard_passed,
            "metric": self.metric,
            "eligible": self.eligible,
            "rejected_reason": self.rejected_reason,
        }


def better(left: float, right: float, direction: MetricDirection) -> bool:
    if direction == "higher":
        return left > right
    return left < right


def not_worse(candidate: float, baseline: float, direction: MetricDirection) -> bool:
    if direction == "higher":
        return candidate >= baseline
    return candidate <= baseline


def parse_metric(stdout: str, key: str | None = None) -> float:
    text = stdout.strip()
    if not text:
        raise EvaluationError("metric command produced empty output")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, bool):
        raise EvaluationError("metric JSON boolean is not a number")
    if isinstance(payload, (int, float)):
        return float(payload)
    if isinstance(payload, dict):
        if key is not None:
            if key not in payload:
                raise EvaluationError(f"metric JSON missing key {key!r}")
            return float(payload[key])
        for candidate_key in ("metric", "score", "value"):
            if candidate_key in payload:
                return float(payload[candidate_key])
    matches = _NUMBER.findall(text)
    if not matches:
        raise EvaluationError(f"could not parse metric from output: {text!r}")
    return float(matches[-1])


def evaluate_diff(
    config: EvalConfig,
    patch_text: str,
    *,
    label: str,
    touched_paths: list[str] | None = None,
) -> EvalResult:
    if touched_paths is not None:
        try:
            assert_unprotected(touched_paths, config.protect)
        except ProtectedPathError as exc:
            return EvalResult(
                label=label,
                applied=False,
                tests_passed=False,
                guard_passed=False,
                metric=None,
                rejected_reason=str(exc),
            )
    try:
        with isolated_worktree(config.repo, config.base) as worktree:
            try:
                apply_patch(worktree, patch_text)
            except GitError as exc:
                return EvalResult(
                    label=label,
                    applied=False,
                    tests_passed=False,
                    guard_passed=False,
                    metric=None,
                    rejected_reason=str(exc),
                )
            _clear_pycache(worktree)
            guard_passed = True
            guard_output = ""
            if config.guard_cmd:
                guard = _run_cmd(config.guard_cmd, worktree, config.timeout)
                guard_output = guard.stdout + guard.stderr
                guard_passed = guard.returncode == 0
                if not guard_passed:
                    return EvalResult(
                        label=label,
                        applied=True,
                        tests_passed=False,
                        guard_passed=False,
                        metric=None,
                        rejected_reason="guard command failed",
                        guard_output=guard_output,
                    )
            test = _run_cmd(config.test_cmd, worktree, config.timeout)
            test_output = test.stdout + test.stderr
            if test.returncode != 0:
                return EvalResult(
                    label=label,
                    applied=True,
                    tests_passed=False,
                    guard_passed=guard_passed,
                    metric=None,
                    rejected_reason="test command failed",
                    test_output=test_output,
                    guard_output=guard_output,
                )
            metric_proc = _run_cmd(config.metric_cmd, worktree, config.timeout)
            metric_output = metric_proc.stdout + metric_proc.stderr
            if metric_proc.returncode != 0:
                return EvalResult(
                    label=label,
                    applied=True,
                    tests_passed=True,
                    guard_passed=guard_passed,
                    metric=None,
                    rejected_reason="metric command failed",
                    test_output=test_output,
                    metric_output=metric_output,
                    guard_output=guard_output,
                )
            try:
                metric = parse_metric(metric_proc.stdout, config.metric_key)
            except (EvaluationError, ValueError, TypeError) as exc:
                return EvalResult(
                    label=label,
                    applied=True,
                    tests_passed=True,
                    guard_passed=guard_passed,
                    metric=None,
                    rejected_reason=str(exc),
                    test_output=test_output,
                    metric_output=metric_output,
                    guard_output=guard_output,
                )
            return EvalResult(
                label=label,
                applied=True,
                tests_passed=True,
                guard_passed=True,
                metric=metric,
                test_output=test_output,
                metric_output=metric_output,
                guard_output=guard_output,
            )
    except GitError as exc:
        return EvalResult(
            label=label,
            applied=False,
            tests_passed=False,
            guard_passed=False,
            metric=None,
            rejected_reason=str(exc),
        )


def evaluate_base(config: EvalConfig) -> EvalResult:
    return evaluate_diff(config, "", label="base")


def _clear_pycache(root: Path) -> None:
    """Remove leftover bytecode caches so scoring cannot import a stale module."""
    for cache_dir in list(root.rglob("__pycache__")):
        if cache_dir.is_dir():
            shutil.rmtree(cache_dir, ignore_errors=True)


def _child_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_cmd(command: str, cwd: Path, timeout: float) -> subprocess.CompletedProcess[str]:
    _clear_pycache(cwd)
    return subprocess.run(
        command,
        cwd=cwd,
        shell=True,
        check=False,
        text=True,
        capture_output=True,
        timeout=timeout,
        env=_child_env(),
    )
