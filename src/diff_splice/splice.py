"""Splice parent diffs against a common base into hybrid file states."""

from __future__ import annotations

from dataclasses import dataclass, field

from diff_splice.apply import apply_unified_diff, emit_unified_diff
from diff_splice.hunk_graph import inspect_diffs
from diff_splice.models import HunkRelation, UnifiedDiff
from diff_splice.protect import assert_unprotected
from diff_splice.resolver import ConflictResolver, FileConflict, Resolution


@dataclass
class SpliceOutcome:
    patch_text: str
    files: dict[str, str | None]
    resolutions: list[dict[str, str]] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    overlapping_pairs: int = 0

    @property
    def ok(self) -> bool:
        return not self.unresolved


def splice_diffs(
    base_files: dict[str, str],
    parents: list[UnifiedDiff],
    resolver: ConflictResolver,
    *,
    protect: tuple[str, ...] = (),
) -> SpliceOutcome:
    if len(parents) < 2:
        raise ValueError("crossover requires at least two parent diffs")
    for parent in parents:
        assert_unprotected(parent.paths(), protect)

    graph = inspect_diffs(parents)
    overlapping = sum(1 for pair in graph.pairs if pair.relation is HunkRelation.OVERLAPPING)

    parent_states: list[dict[str, str | None]] = []
    for parent in parents:
        parent_states.append(apply_unified_diff(base_files, parent))

    paths = sorted(
        set(base_files)
        | {path for parent in parents for path in parent.paths()}
        | {path for state in parent_states for path in state}
    )

    merged: dict[str, str | None] = dict(base_files)
    resolutions: list[dict[str, str]] = []
    unresolved: list[str] = []

    labels = [parent.source for parent in parents]
    for path in paths:
        base_text = base_files.get(path)
        versions: list[tuple[str, str | None]] = []
        for label, state in zip(labels, parent_states, strict=True):
            versions.append((label, state.get(path, base_text)))
        chosen, notes, failed = _merge_path(path, base_text, versions, resolver)
        resolutions.extend(notes)
        unresolved.extend(failed)
        merged[path] = chosen

    # Drop unchanged files from the emitted patch; keep deletions as None.
    emit_state: dict[str, str | None] = {}
    for path, content in merged.items():
        original = base_files.get(path)
        if content != original or (path not in base_files and content is not None):
            emit_state[path] = content
    patch = emit_unified_diff(base_files, {**base_files, **emit_state})
    return SpliceOutcome(
        patch_text=patch,
        files=merged,
        resolutions=resolutions,
        unresolved=unresolved,
        overlapping_pairs=overlapping,
    )


def _merge_path(
    path: str,
    base_text: str | None,
    versions: list[tuple[str, str | None]],
    resolver: ConflictResolver,
) -> tuple[str | None, list[dict[str, str]], list[str]]:
    notes: list[dict[str, str]] = []
    failed: list[str] = []
    current_label = "base"
    current = base_text
    for label, candidate in versions:
        if candidate == current:
            continue
        if current == base_text:
            current = candidate
            current_label = label
            notes.append(
                {
                    "path": path,
                    "strategy": "take-parent",
                    "detail": f"took {label}",
                }
            )
            continue
        if candidate == base_text:
            continue
        resolution = _resolve_texts(
            path=path,
            base_text=base_text,
            ours_label=current_label,
            ours=current,
            theirs_label=label,
            theirs=candidate,
            resolver=resolver,
        )
        notes.append(
            {
                "path": path,
                "strategy": resolution.strategy,
                "detail": resolution.detail,
            }
        )
        if resolution.unresolved:
            failed.append(f"{path}: {resolution.detail}")
            return current, notes, failed
        current = resolution.text
        current_label = f"{current_label}+{label}"
    return current, notes, failed


def _resolve_texts(
    *,
    path: str,
    base_text: str | None,
    ours_label: str,
    ours: str | None,
    theirs_label: str,
    theirs: str | None,
    resolver: ConflictResolver,
) -> Resolution:
    if ours is None and theirs is None:
        return Resolution(
            text=None,
            strategy="both-deleted",
            unresolved=False,
            detail="both deleted",
        )
    if ours is None and theirs is not None:
        if base_text is None:
            return Resolution(
                text=theirs,
                strategy="take-theirs",
                unresolved=False,
                detail="ours deleted a missing file",
            )
        return Resolution(
            text=None,
            strategy="delete-vs-edit",
            unresolved=True,
            detail=f"{ours_label} deleted {path} while {theirs_label} edited it",
        )
    if theirs is None and ours is not None:
        if base_text is None:
            return Resolution(
                text=ours,
                strategy="take-ours",
                unresolved=False,
                detail="theirs deleted a missing file",
            )
        return Resolution(
            text=None,
            strategy="edit-vs-delete",
            unresolved=True,
            detail=f"{theirs_label} deleted {path} while {ours_label} edited it",
        )
    assert ours is not None and theirs is not None
    conflict = FileConflict(
        path=path,
        base="" if base_text is None else base_text,
        ours=ours,
        theirs=theirs,
        ours_label=ours_label,
        theirs_label=theirs_label,
    )
    return resolver.resolve(conflict)
