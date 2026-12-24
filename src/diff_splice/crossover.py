"""Evolutionary crossover: splice parents, evaluate hybrids, keep winners."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from diff_splice.evaluate import EvalConfig, EvalResult, better, evaluate_base, evaluate_diff
from diff_splice.gitops import resolve_commit, snapshot_files
from diff_splice.models import UnifiedDiff
from diff_splice.parser import parse_diff_file
from diff_splice.protect import ProtectedPathError, assert_unprotected
from diff_splice.resolver import ConflictResolver, build_resolver
from diff_splice.splice import SpliceOutcome, splice_diffs


@dataclass
class CrossoverResult:
    base_eval: EvalResult
    parent_evals: list[EvalResult]
    hybrid_eval: EvalResult | None
    splice: SpliceOutcome | None
    winner_label: str
    winner_metric: float | None
    winner_patch: str
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "base": self.base_eval.as_dict(),
            "parents": [item.as_dict() for item in self.parent_evals],
            "hybrid": None if self.hybrid_eval is None else self.hybrid_eval.as_dict(),
            "winner_label": self.winner_label,
            "winner_metric": self.winner_metric,
            "notes": self.notes,
            "resolutions": [] if self.splice is None else self.splice.resolutions,
            "unresolved": [] if self.splice is None else self.splice.unresolved,
            "overlapping_pairs": 0 if self.splice is None else self.splice.overlapping_pairs,
        }


def load_diffs(paths: list[Path]) -> list[UnifiedDiff]:
    return [parse_diff_file(path) for path in paths]


def crossover_diffs(
    config: EvalConfig,
    parents: list[UnifiedDiff],
    *,
    resolver: ConflictResolver | None = None,
) -> CrossoverResult:
    if len(parents) < 2:
        raise ValueError("crossover requires at least two parent diffs")
    resolver = resolver or build_resolver("deterministic")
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
    notes: list[str] = []
    for parent in parents:
        try:
            assert_unprotected(parent.paths(), config.protect)
        except ProtectedPathError as exc:
            notes.append(f"{parent.source}: {exc}")

    base_eval = evaluate_base(config)
    parent_evals: list[EvalResult] = []
    parent_patches: dict[str, str] = {}
    for parent in parents:
        parent_patches[parent.source] = parent.raw or parent.render()
        parent_evals.append(
            evaluate_diff(
                config,
                parent_patches[parent.source],
                label=parent.source,
                touched_paths=parent.paths(),
            )
        )

    needed_paths = sorted({path for parent in parents for path in parent.paths()})
    # Snapshot the whole tree so three-way merges see complete files.
    base_files = snapshot_files(config.repo, commit)
    for path in needed_paths:
        base_files.setdefault(path, "")

    splice: SpliceOutcome | None
    hybrid_eval: EvalResult | None
    try:
        splice = splice_diffs(base_files, parents, resolver, protect=config.protect)
    except ProtectedPathError as exc:
        splice = None
        hybrid_eval = EvalResult(
            label="hybrid",
            applied=False,
            tests_passed=False,
            guard_passed=False,
            metric=None,
            rejected_reason=str(exc),
        )
        notes.append(str(exc))
    else:
        if not splice.ok:
            hybrid_eval = EvalResult(
                label="hybrid",
                applied=False,
                tests_passed=False,
                guard_passed=False,
                metric=None,
                rejected_reason="; ".join(splice.unresolved),
            )
            notes.extend(splice.unresolved)
        else:
            hybrid_eval = evaluate_diff(
                config,
                splice.patch_text,
                label="hybrid",
                touched_paths=_touched(splice),
            )

    winner_label = "base"
    winner_metric = base_eval.metric if base_eval.eligible else None
    winner_patch = ""
    contenders: list[tuple[str, EvalResult, str]] = [("base", base_eval, "")]
    for parent, evaluation in zip(parents, parent_evals, strict=True):
        contenders.append((parent.source, evaluation, parent_patches[parent.source]))
    if hybrid_eval is not None and splice is not None:
        contenders.append(("hybrid", hybrid_eval, splice.patch_text))

    for label, evaluation, patch in contenders:
        if not evaluation.eligible or evaluation.metric is None:
            continue
        if winner_metric is None or better(
            evaluation.metric, winner_metric, config.metric_direction
        ):
            winner_label = label
            winner_metric = evaluation.metric
            winner_patch = patch

    return CrossoverResult(
        base_eval=base_eval,
        parent_evals=parent_evals,
        hybrid_eval=hybrid_eval,
        splice=splice,
        winner_label=winner_label,
        winner_metric=winner_metric,
        winner_patch=winner_patch,
        notes=notes,
    )


def _touched(splice: SpliceOutcome) -> list[str]:
    paths: list[str] = []
    for path, _content in splice.files.items():
        paths.append(path)
    if splice.patch_text:
        from diff_splice.parser import DiffParseError, parse_unified_diff

        try:
            parsed = parse_unified_diff(splice.patch_text, source="hybrid")
            return parsed.paths()
        except DiffParseError:
            return paths
    return []
