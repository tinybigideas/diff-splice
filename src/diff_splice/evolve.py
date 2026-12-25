"""Tournament runner over a directory of candidate diffs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from diff_splice.ablate import AblationReport, ablate_diff
from diff_splice.crossover import crossover_diffs
from diff_splice.evaluate import EvalConfig, EvalResult, better, evaluate_diff
from diff_splice.hunk_graph import inspect_diffs
from diff_splice.models import UnifiedDiff
from diff_splice.parser import parse_diff_file, parse_unified_diff
from diff_splice.protect import ProtectedPathError, assert_unprotected
from diff_splice.resolver import ConflictResolver, build_resolver
from diff_splice.splice import SpliceStrategy


@dataclass
class PairAttempt:
    left: str
    right: str
    compatible: bool
    overlapping: int
    disjoint: int
    hybrid_metric: float | None
    winner_label: str
    notes: str

    def as_dict(self) -> dict[str, object]:
        return {
            "left": self.left,
            "right": self.right,
            "compatible": self.compatible,
            "overlapping": self.overlapping,
            "disjoint": self.disjoint,
            "hybrid_metric": self.hybrid_metric,
            "winner_label": self.winner_label,
            "notes": self.notes,
        }


@dataclass
class EvolveResult:
    parent_evals: list[EvalResult]
    pairs: list[PairAttempt]
    winner_label: str
    winner_metric: float | None
    winner_patch: str
    ablation: AblationReport | None
    ledger: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "parents": [item.as_dict() for item in self.parent_evals],
            "pairs": [item.as_dict() for item in self.pairs],
            "winner_label": self.winner_label,
            "winner_metric": self.winner_metric,
            "ablation": None if self.ablation is None else self.ablation.as_dict(),
            "ledger": self.ledger,
        }


def load_diff_dir(directory: Path) -> list[UnifiedDiff]:
    paths = sorted(
        [
            path
            for path in directory.iterdir()
            if path.is_file() and path.suffix in {".diff", ".patch"}
        ]
    )
    if len(paths) < 2:
        raise ValueError(f"need at least two .diff/.patch files in {directory}")
    return [parse_diff_file(path) for path in paths]


def evolve_bank(
    config: EvalConfig,
    diffs: list[UnifiedDiff],
    *,
    resolver: ConflictResolver | None = None,
    ablate_winners: bool = True,
    strategy: SpliceStrategy = "auto",
) -> EvolveResult:
    resolver = resolver or build_resolver("deterministic")
    parent_evals: list[EvalResult] = []
    eligible_parents: list[tuple[UnifiedDiff, EvalResult]] = []
    for diff in diffs:
        try:
            assert_unprotected(diff.paths(), config.protect)
        except ProtectedPathError as exc:
            parent_evals.append(
                EvalResult(
                    label=diff.source,
                    applied=False,
                    tests_passed=False,
                    guard_passed=False,
                    metric=None,
                    rejected_reason=str(exc),
                )
            )
            continue
        evaluation = evaluate_diff(
            config,
            diff.raw or diff.render(),
            label=diff.source,
            touched_paths=diff.paths(),
        )
        parent_evals.append(evaluation)
        if evaluation.eligible:
            eligible_parents.append((diff, evaluation))

    winner_label = "none"
    winner_metric: float | None = None
    winner_patch = ""
    winner_diff: UnifiedDiff | None = None
    for diff, evaluation in eligible_parents:
        if evaluation.metric is None:
            continue
        if winner_metric is None or better(
            evaluation.metric, winner_metric, config.metric_direction
        ):
            winner_label = diff.source
            winner_metric = evaluation.metric
            winner_patch = diff.raw or diff.render()
            winner_diff = diff

    pairs: list[PairAttempt] = []
    ordered = [item[0] for item in eligible_parents]
    for i, left in enumerate(ordered):
        for right in ordered[i + 1 :]:
            graph = inspect_diffs([left, right])
            counts = graph.counts()
            compatible = counts["disjoint"] + counts["adjacent"] > 0 or counts["overlapping"] > 0
            # Always attempt a splice; overlapping pairs go through the resolver.
            result = crossover_diffs(config, [left, right], resolver=resolver, strategy=strategy)
            hybrid_metric = None if result.hybrid_eval is None else result.hybrid_eval.metric
            notes = "; ".join(result.notes)
            pairs.append(
                PairAttempt(
                    left=left.source,
                    right=right.source,
                    compatible=compatible,
                    overlapping=counts["overlapping"],
                    disjoint=counts["disjoint"],
                    hybrid_metric=hybrid_metric,
                    winner_label=result.winner_label,
                    notes=notes,
                )
            )
            if (
                result.hybrid_eval is not None
                and result.hybrid_eval.eligible
                and result.hybrid_eval.metric is not None
                and result.winner_label == "hybrid"
                and (
                    winner_metric is None
                    or better(result.hybrid_eval.metric, winner_metric, config.metric_direction)
                )
            ):
                winner_label = f"hybrid:{left.source}+{right.source}"
                winner_metric = result.hybrid_eval.metric
                winner_patch = result.winner_patch
                winner_diff = (
                    parse_unified_diff(winner_patch, source=winner_label)
                    if winner_patch.strip()
                    else None
                )

    ablation: AblationReport | None = None
    if (
        ablate_winners
        and winner_diff is not None
        and winner_patch.strip()
        and winner_label.startswith("hybrid:")
    ):
        ablation = ablate_diff(config, winner_diff)
        if (
            ablation.minimal_eval.eligible
            and ablation.minimal_eval.metric is not None
            and (
                winner_metric is None
                or not _worse(ablation.minimal_eval.metric, winner_metric, config.metric_direction)
            )
        ):
            winner_patch = ablation.minimal_patch
            winner_metric = ablation.minimal_eval.metric
            winner_label = f"{winner_label}:ablated"

    ledger: dict[str, object] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "base": config.base,
        "metric_direction": config.metric_direction,
        "parents": [item.as_dict() for item in parent_evals],
        "pairs": [item.as_dict() for item in pairs],
        "winner_label": winner_label,
        "winner_metric": winner_metric,
        "ablation": None if ablation is None else ablation.as_dict(),
    }
    return EvolveResult(
        parent_evals=parent_evals,
        pairs=pairs,
        winner_label=winner_label,
        winner_metric=winner_metric,
        winner_patch=winner_patch,
        ablation=ablation,
        ledger=ledger,
    )


def _worse(candidate: float, baseline: float, direction: str) -> bool:
    if direction == "higher":
        return candidate < baseline
    return candidate > baseline
