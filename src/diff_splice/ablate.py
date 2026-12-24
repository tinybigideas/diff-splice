"""Leave-one-out and greedy backward hunk ablation."""

from __future__ import annotations

from dataclasses import dataclass, field

from diff_splice.apply import apply_hunks, apply_unified_diff, emit_unified_diff
from diff_splice.evaluate import EvalConfig, EvalResult, evaluate_diff, not_worse
from diff_splice.gitops import resolve_commit, snapshot_files
from diff_splice.models import Hunk, UnifiedDiff
from diff_splice.parser import parse_unified_diff
from diff_splice.protect import assert_unprotected
from diff_splice.report import markdown_table


@dataclass
class HunkContribution:
    hunk_id: str
    path: str
    header: str
    span: tuple[int, int]
    metric_without: float | None
    marginal: float | None
    tests_passed_without: bool
    kept: bool
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "hunk_id": self.hunk_id,
            "path": self.path,
            "header": self.header,
            "span": list(self.span),
            "metric_without": self.metric_without,
            "marginal": self.marginal,
            "tests_passed_without": self.tests_passed_without,
            "kept": self.kept,
            "reason": self.reason,
        }


@dataclass
class AblationReport:
    baseline: EvalResult
    contributions: list[HunkContribution]
    minimal_eval: EvalResult
    minimal_patch: str
    dropped: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "baseline": self.baseline.as_dict(),
            "minimal": self.minimal_eval.as_dict(),
            "dropped": self.dropped,
            "contributions": [item.as_dict() for item in self.contributions],
        }

    def render_markdown(self) -> str:
        rows = [
            [
                item.hunk_id,
                item.path,
                item.header.replace("|", "\\|"),
                _fmt(item.metric_without),
                _fmt(item.marginal),
                "yes" if item.kept else "no",
                item.reason,
            ]
            for item in self.contributions
        ]
        table = markdown_table(
            [
                "Hunk",
                "File",
                "Header",
                "Metric without",
                "Marginal",
                "Kept",
                "Reason",
            ],
            rows,
        )
        lines = [
            "# Ablation report",
            "",
            f"- Baseline metric: `{_fmt(self.baseline.metric)}`",
            f"- Minimal metric: `{_fmt(self.minimal_eval.metric)}`",
            f"- Dropped hunks: {', '.join(self.dropped) if self.dropped else '(none)'}",
            "",
            table,
        ]
        return "\n".join(lines)


def ablate_diff(config: EvalConfig, diff: UnifiedDiff) -> AblationReport:
    commit = resolve_commit(config.repo, config.base)
    config = EvalConfig(
        repo=config.repo,
        base=commit,
        test_cmd=config.test_cmd,
        metric_cmd=config.metric_cmd,
        metric_direction=config.metric_direction,
        guard_cmd=config.guard_cmd,
        protect=config.protect,
        timeout=config.timeout,
        metric_key=config.metric_key,
    )
    assert_unprotected(diff.paths(), config.protect)
    base_files = snapshot_files(config.repo, commit)
    full_patch = diff.raw or diff.render()
    baseline = evaluate_diff(
        config, full_patch, label=diff.source, touched_paths=diff.paths()
    )
    # Re-diff at zero context so nearby independent edits become separate units.
    applied = apply_unified_diff(base_files, diff)
    exploded_text = emit_unified_diff(base_files, applied, source=diff.source, context=0)
    exploded = (
        parse_unified_diff(exploded_text, source=diff.source)
        if exploded_text.strip()
        else diff
    )
    hunks = _indexed_hunks(exploded)
    contributions: list[HunkContribution] = []

    for hunk in hunks:
        remaining = [item for item in hunks if item.hunk_id != hunk.hunk_id]
        patch = _patch_from_hunks(base_files, remaining, source=f"loo-{hunk.hunk_id}")
        evaluation = evaluate_diff(
            config,
            patch,
            label=f"without:{hunk.hunk_id}",
            touched_paths=_paths_of(remaining),
        )
        marginal = _marginal(baseline, evaluation, config.metric_direction)
        can_drop = (
            baseline.eligible
            and evaluation.eligible
            and baseline.metric is not None
            and evaluation.metric is not None
            and not_worse(evaluation.metric, baseline.metric, config.metric_direction)
        )
        contributions.append(
            HunkContribution(
                hunk_id=hunk.hunk_id,
                path=hunk.path,
                header=hunk.header,
                span=hunk.changed_old_span(),
                metric_without=evaluation.metric,
                marginal=marginal,
                tests_passed_without=evaluation.tests_passed,
                kept=not can_drop,
                reason=_loo_reason(evaluation, can_drop),
            )
        )

    kept = list(hunks)
    dropped: list[str] = []
    changed = True
    current_eval = baseline
    while changed:
        changed = False
        ranked = sorted(
            kept,
            key=lambda item: _drop_rank(item, contributions),
        )
        for hunk in ranked:
            trial = [item for item in kept if item.hunk_id != hunk.hunk_id]
            patch = _patch_from_hunks(base_files, trial, source="ablate-trial")
            evaluation = evaluate_diff(
                config,
                patch,
                label=f"greedy-without:{hunk.hunk_id}",
                touched_paths=_paths_of(trial),
            )
            if (
                evaluation.eligible
                and current_eval.metric is not None
                and evaluation.metric is not None
                and not_worse(evaluation.metric, current_eval.metric, config.metric_direction)
            ):
                kept = trial
                dropped.append(hunk.hunk_id)
                current_eval = evaluation
                changed = True
                break

    minimal_patch = _patch_from_hunks(base_files, kept, source="minimal")
    minimal_eval = evaluate_diff(
        config,
        minimal_patch,
        label="minimal",
        touched_paths=_paths_of(kept),
    )
    kept_ids = {item.hunk_id for item in kept}
    for contribution in contributions:
        contribution.kept = contribution.hunk_id in kept_ids
        if contribution.hunk_id in dropped:
            contribution.reason = "dropped by greedy backward ablation"
    return AblationReport(
        baseline=baseline,
        contributions=contributions,
        minimal_eval=minimal_eval,
        minimal_patch=minimal_patch,
        dropped=dropped,
    )


def _indexed_hunks(diff: UnifiedDiff) -> list[Hunk]:
    hunks: list[Hunk] = []
    for file_diff in diff.files:
        for hunk in file_diff.hunks:
            hunk.candidate = diff.source
            hunk.path = file_diff.path
            hunks.append(hunk)
    return hunks


def _patch_from_hunks(base_files: dict[str, str], hunks: list[Hunk], *, source: str) -> str:
    if not hunks:
        return ""
    rebuilt = _diff_from_remaining(base_files, hunks, source=source)
    return rebuilt.raw or rebuilt.render()


def _diff_from_remaining(
    base_files: dict[str, str], hunks: list[Hunk], *, source: str
) -> UnifiedDiff:
    by_path: dict[str, list[Hunk]] = {}
    for hunk in hunks:
        by_path.setdefault(hunk.path, []).append(hunk)
    new_files: dict[str, str | None] = dict(base_files)
    for path, path_hunks in by_path.items():
        start = base_files.get(path, "")
        new_files[path] = apply_hunks(start, path_hunks)
    text = emit_unified_diff(base_files, new_files, source=source)
    if not text.strip():
        return UnifiedDiff(source=source, files=[], raw="")
    parsed = parse_unified_diff(text, source=source)
    parsed.raw = text
    return parsed


def _paths_of(hunks: list[Hunk]) -> list[str]:
    return sorted({hunk.path for hunk in hunks})


def _marginal(baseline: EvalResult, without: EvalResult, direction: str) -> float | None:
    if baseline.metric is None or without.metric is None:
        return None
    if direction == "higher":
        return baseline.metric - without.metric
    return without.metric - baseline.metric


def _loo_reason(evaluation: EvalResult, can_drop: bool) -> str:
    if not evaluation.tests_passed:
        return "removal fails tests"
    if not evaluation.eligible:
        return evaluation.rejected_reason or "removal is ineligible"
    if can_drop:
        return "removal preserves or improves the metric"
    return "removal worsens the metric"


def _drop_rank(hunk: Hunk, contributions: list[HunkContribution]) -> tuple[int, float, str]:
    match = next((item for item in contributions if item.hunk_id == hunk.hunk_id), None)
    if match is None or match.marginal is None:
        return (1, 0.0, hunk.hunk_id)
    return (0, match.marginal, hunk.hunk_id)


def _fmt(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.6g}"
