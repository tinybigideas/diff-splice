"""Classify hunk pairs across candidate diffs against a common base."""

from __future__ import annotations

from dataclasses import dataclass, field

from diff_splice.models import Hunk, HunkRelation, UnifiedDiff


@dataclass(frozen=True)
class HunkPairDiagnostic:
    left_id: str
    right_id: str
    path: str
    relation: HunkRelation
    left_range: tuple[int, int]
    right_range: tuple[int, int]
    detail: str
    left_intervals: tuple[tuple[int, int], ...] = ()
    right_intervals: tuple[tuple[int, int], ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "left_id": self.left_id,
            "right_id": self.right_id,
            "path": self.path,
            "relation": self.relation.value,
            "left_range": list(self.left_range),
            "right_range": list(self.right_range),
            "left_intervals": [list(item) for item in self.left_intervals],
            "right_intervals": [list(item) for item in self.right_intervals],
            "detail": self.detail,
        }


@dataclass
class HunkGraph:
    candidates: list[str]
    pairs: list[HunkPairDiagnostic] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        tallies = {relation.value: 0 for relation in HunkRelation}
        for pair in self.pairs:
            tallies[pair.relation.value] += 1
        return tallies

    def as_dict(self) -> dict[str, object]:
        return {
            "candidates": self.candidates,
            "files": self.files,
            "counts": self.counts(),
            "pairs": [pair.as_dict() for pair in self.pairs],
        }

    def render_text(self) -> str:
        lines = [
            f"Candidates: {', '.join(self.candidates)}",
            f"Files: {', '.join(self.files) if self.files else '(none)'}",
            (
                "Pair counts: "
                f"disjoint={self.counts()['disjoint']} "
                f"adjacent={self.counts()['adjacent']} "
                f"overlapping={self.counts()['overlapping']}"
            ),
            "",
        ]
        if not self.pairs:
            lines.append("No cross-candidate hunk pairs.")
            return "\n".join(lines) + "\n"
        for pair in self.pairs:
            left = _format_intervals(pair.left_intervals or (pair.left_range,))
            right = _format_intervals(pair.right_intervals or (pair.right_range,))
            lines.append(
                f"{pair.path}: {pair.left_id} {left} vs {pair.right_id} {right} "
                f"→ {pair.relation.value} ({pair.detail})"
            )
        return "\n".join(lines) + "\n"


def inspect_diffs(diffs: list[UnifiedDiff]) -> HunkGraph:
    if len(diffs) < 2:
        raise ValueError("inspect requires at least two diffs")
    files = sorted({path for diff in diffs for path in diff.paths()})
    graph = HunkGraph(candidates=[diff.source for diff in diffs], files=files)
    for i, left in enumerate(diffs):
        for right in diffs[i + 1 :]:
            graph.pairs.extend(_pairs_between(left, right))
    return graph


def classify_spans(left: tuple[int, int], right: tuple[int, int]) -> HunkRelation:
    left_empty = left[0] == left[1]
    right_empty = right[0] == right[1]
    if left_empty and right_empty:
        if left[0] == right[0]:
            return HunkRelation.OVERLAPPING
        if abs(left[0] - right[0]) == 1:
            return HunkRelation.ADJACENT
        return HunkRelation.DISJOINT
    if left_empty:
        return _point_vs_span(left[0], right)
    if right_empty:
        return _point_vs_span(right[0], left)
    if left[0] < right[1] and right[0] < left[1]:
        return HunkRelation.OVERLAPPING
    if left[1] == right[0] or right[1] == left[0]:
        return HunkRelation.ADJACENT
    return HunkRelation.DISJOINT


def classify_hunks(left: Hunk, right: Hunk) -> HunkRelation:
    relations = [
        classify_spans(left_span, right_span)
        for left_span in left.changed_old_intervals()
        for right_span in right.changed_old_intervals()
    ]
    if HunkRelation.OVERLAPPING in relations:
        return HunkRelation.OVERLAPPING
    if HunkRelation.ADJACENT in relations:
        return HunkRelation.ADJACENT
    return HunkRelation.DISJOINT


def _point_vs_span(point: int, span: tuple[int, int]) -> HunkRelation:
    start, end = span
    if start < point < end:
        return HunkRelation.OVERLAPPING
    if point in {start, end}:
        return HunkRelation.ADJACENT
    return HunkRelation.DISJOINT


def _pairs_between(left: UnifiedDiff, right: UnifiedDiff) -> list[HunkPairDiagnostic]:
    diagnostics: list[HunkPairDiagnostic] = []
    left_files = left.file_map()
    right_files = right.file_map()
    shared = sorted(set(left_files) & set(right_files))
    for path in shared:
        left_file = left_files[path]
        right_file = right_files[path]
        file_relation = _file_level_relation(left_file.is_new, left_file.is_deleted,
                                             right_file.is_new, right_file.is_deleted)
        if file_relation is not None:
            diagnostics.append(
                HunkPairDiagnostic(
                    left_id=f"{left.source}:{path}:file",
                    right_id=f"{right.source}:{path}:file",
                    path=path,
                    relation=file_relation,
                    left_range=(0, 0),
                    right_range=(0, 0),
                    detail="file-level add/delete interaction",
                    left_intervals=((0, 0),),
                    right_intervals=((0, 0),),
                )
            )
        for left_hunk in left_file.hunks:
            for right_hunk in right_file.hunks:
                relation = classify_hunks(left_hunk, right_hunk)
                left_span = left_hunk.changed_old_span()
                right_span = right_hunk.changed_old_span()
                diagnostics.append(
                    HunkPairDiagnostic(
                        left_id=left_hunk.hunk_id,
                        right_id=right_hunk.hunk_id,
                        path=path,
                        relation=relation,
                        left_range=left_span,
                        right_range=right_span,
                        detail=_interval_detail(
                            relation,
                            left_hunk.changed_old_intervals(),
                            right_hunk.changed_old_intervals(),
                        ),
                        left_intervals=tuple(left_hunk.changed_old_intervals()),
                        right_intervals=tuple(right_hunk.changed_old_intervals()),
                    )
                )
    return diagnostics


def _file_level_relation(
    left_new: bool, left_deleted: bool, right_new: bool, right_deleted: bool
) -> HunkRelation | None:
    if left_new and right_new:
        return HunkRelation.OVERLAPPING
    if left_deleted and right_deleted:
        return HunkRelation.OVERLAPPING
    if (left_deleted and not right_deleted) or (right_deleted and not left_deleted):
        return HunkRelation.OVERLAPPING
    return None


def _interval_detail(
    relation: HunkRelation,
    left: list[tuple[int, int]],
    right: list[tuple[int, int]],
) -> str:
    left_txt = ",".join(_format_span(item) for item in left)
    right_txt = ",".join(_format_span(item) for item in right)
    if relation is HunkRelation.OVERLAPPING:
        return f"changed spans overlap: {left_txt} ∩ {right_txt}"
    if relation is HunkRelation.ADJACENT:
        return f"changed spans touch: {left_txt} | {right_txt}"
    return f"changed spans are separate: {left_txt} ; {right_txt}"


def _format_span(span: tuple[int, int]) -> str:
    start, end = span
    # Display 1-indexed inclusive ranges for humans; insertions as a point.
    if start == end:
        return f"[insert@{start}]"
    return f"[{start + 1}-{end}]"


def _format_intervals(intervals: tuple[tuple[int, int], ...]) -> str:
    return ",".join(_format_span(item) for item in intervals)
