"""Splice parent diffs against a common base into hybrid file states."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from diff_splice.apply import apply_unified_diff, emit_unified_diff
from diff_splice.ast_splice import ast_splice_file
from diff_splice.hunk_graph import inspect_diffs
from diff_splice.languages import ast_supported
from diff_splice.models import HunkRelation, UnifiedDiff
from diff_splice.protect import assert_unprotected
from diff_splice.resolver import ConflictResolver, FileConflict, Resolution
from diff_splice.symbols import syntax_ok

SpliceStrategy = Literal["auto", "three-way", "ast"]


@dataclass
class SpliceOutcome:
    patch_text: str
    files: dict[str, str | None]
    resolutions: list[dict[str, str]] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    overlapping_pairs: int = 0
    strategy: str = "three-way"
    alternatives: list[SpliceOutcome] = field(default_factory=list)
    symbol_notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.unresolved


def splice_diffs(
    base_files: dict[str, str],
    parents: list[UnifiedDiff],
    resolver: ConflictResolver,
    *,
    protect: tuple[str, ...] = (),
    strategy: SpliceStrategy = "auto",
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
    symbol_notes: list[str] = []
    used_strategies: set[str] = set()
    path_alternatives: dict[str, list[str]] = {}

    labels = [parent.source for parent in parents]
    for path in paths:
        base_text = base_files.get(path)
        versions: list[tuple[str, str | None]] = []
        for label, state in zip(labels, parent_states, strict=True):
            versions.append((label, state.get(path, base_text)))
        chosen, notes, failed, extras, path_strategy, path_notes = _merge_path(
            path,
            base_text,
            versions,
            resolver,
            strategy=strategy,
        )
        resolutions.extend(notes)
        unresolved.extend(failed)
        symbol_notes.extend(path_notes)
        if path_strategy:
            used_strategies.add(path_strategy)
        if extras:
            path_alternatives[path] = extras
        merged[path] = chosen

    primary = _outcome_from_merge(
        base_files,
        merged,
        resolutions,
        unresolved,
        overlapping,
        _overall_strategy(strategy, used_strategies),
        symbol_notes,
    )
    if primary.ok and path_alternatives and len(parents) == 2:
        primary.alternatives = _build_alternatives(
            base_files,
            merged,
            path_alternatives,
            resolutions,
            overlapping,
            primary.strategy,
            symbol_notes,
        )
    return primary


def _overall_strategy(requested: SpliceStrategy, used: set[str]) -> str:
    if "ast-splice" in used:
        return "ast-splice"
    if requested == "ast":
        return "ast-splice"
    if requested == "three-way":
        return "three-way"
    if used:
        return "three-way"
    return "three-way"


def _outcome_from_merge(
    base_files: dict[str, str],
    merged: dict[str, str | None],
    resolutions: list[dict[str, str]],
    unresolved: list[str],
    overlapping: int,
    strategy: str,
    symbol_notes: list[str],
) -> SpliceOutcome:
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
        strategy=strategy,
        symbol_notes=symbol_notes,
    )


def _build_alternatives(
    base_files: dict[str, str],
    merged: dict[str, str | None],
    path_alternatives: dict[str, list[str]],
    resolutions: list[dict[str, str]],
    overlapping: int,
    strategy: str,
    symbol_notes: list[str],
) -> list[SpliceOutcome]:
    alternatives: list[SpliceOutcome] = []
    # Bound the cartesian product: at most one alternative path is typical.
    paths = sorted(path_alternatives)
    combos: list[dict[str, str]] = [{}]
    for path in paths:
        next_combos: list[dict[str, str]] = []
        for combo in combos:
            for text in path_alternatives[path]:
                updated = dict(combo)
                updated[path] = text
                next_combos.append(updated)
                if len(next_combos) >= 8:
                    break
            if len(next_combos) >= 8:
                break
        combos = next_combos
    for combo in combos:
        files = dict(merged)
        files.update(combo)
        alt_resolutions = [
            *resolutions,
            {
                "path": ",".join(sorted(combo)),
                "strategy": "ast-splice",
                "detail": "alternative symbol-level hybrid",
            },
        ]
        outcome = _outcome_from_merge(
            base_files,
            files,
            alt_resolutions,
            [],
            overlapping,
            strategy,
            symbol_notes,
        )
        if outcome.patch_text != "":
            alternatives.append(outcome)
    return alternatives


def _merge_path(
    path: str,
    base_text: str | None,
    versions: list[tuple[str, str | None]],
    resolver: ConflictResolver,
    *,
    strategy: SpliceStrategy,
) -> tuple[str | None, list[dict[str, str]], list[str], list[str], str, list[str]]:
    notes: list[dict[str, str]] = []
    failed: list[str] = []
    extras: list[str] = []
    path_notes: list[str] = []
    path_strategy = ""
    current_label = "base"
    current = base_text
    original_versions = list(versions)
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
            strategy=strategy,
        )
        notes.append(
            {
                "path": path,
                "strategy": resolution.strategy,
                "detail": resolution.detail,
            }
        )
        path_notes.extend(resolution.symbol_notes)
        if resolution.strategy == "ast-splice":
            path_strategy = "ast-splice"
        elif resolution.strategy == "three-way" and not path_strategy:
            path_strategy = "three-way"
        if resolution.unresolved:
            failed.append(f"{path}: {resolution.detail}")
            return current, notes, failed, extras, path_strategy, path_notes
        extras.extend(resolution.alternatives)
        current = resolution.text
        current_label = f"{current_label}+{label}"
    # If AST was requested explicitly, prefer a symbol splice of the original parents
    # even when three-way would have succeeded, provided we still have two texts.
    if (
        strategy == "ast"
        and ast_supported(path)
        and base_text is not None
        and current is not None
        and path_strategy != "ast-splice"
    ):
        parent_texts = [text for _label, text in original_versions if text is not None]
        unique_changed = [text for text in parent_texts if text != base_text]
        if len(unique_changed) >= 2:
            ast_resolution = _ast_resolution(path, base_text, unique_changed[0], unique_changed[1])
            if not ast_resolution.unresolved and ast_resolution.text is not None:
                notes.append(
                    {
                        "path": path,
                        "strategy": ast_resolution.strategy,
                        "detail": ast_resolution.detail,
                    }
                )
                path_notes.extend(ast_resolution.symbol_notes)
                extras = list(ast_resolution.alternatives)
                current = ast_resolution.text
                path_strategy = "ast-splice"
    return current, notes, failed, extras, path_strategy, path_notes


def _resolve_texts(
    *,
    path: str,
    base_text: str | None,
    ours_label: str,
    ours: str | None,
    theirs_label: str,
    theirs: str | None,
    resolver: ConflictResolver,
    strategy: SpliceStrategy,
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
    if strategy == "ast" and ast_supported(path) and base_text is not None:
        ast_resolution = _ast_resolution(path, base_text, ours, theirs)
        if not ast_resolution.unresolved:
            return ast_resolution
        # Fall through to the configured resolver if AST splice cannot proceed.
    conflict = FileConflict(
        path=path,
        base="" if base_text is None else base_text,
        ours=ours,
        theirs=theirs,
        ours_label=ours_label,
        theirs_label=theirs_label,
    )
    resolution = resolver.resolve(conflict)
    if (
        resolution.unresolved
        and strategy in {"auto", "ast"}
        and ast_supported(path)
        and base_text is not None
        and _resolver_allows_ast_fallback(resolver)
    ):
        ast_resolution = _ast_resolution(path, base_text, ours, theirs)
        if not ast_resolution.unresolved:
            return Resolution(
                text=ast_resolution.text,
                strategy="ast-splice",
                unresolved=False,
                detail=(f"{resolution.detail}; fell back to AST splice ({ast_resolution.detail})"),
                alternatives=tuple(ast_resolution.alternatives),
                symbol_notes=tuple(ast_resolution.symbol_notes),
            )
        return Resolution(
            text=None,
            strategy=resolution.strategy,
            unresolved=True,
            detail=f"{resolution.detail}; AST splice failed ({ast_resolution.detail})",
            symbol_notes=tuple(ast_resolution.symbol_notes),
        )
    return resolution


def _resolver_allows_ast_fallback(resolver: ConflictResolver) -> bool:
    strategy = getattr(resolver, "strategy", "three-way")
    # ours/theirs/fail are explicit user choices; do not override them.
    return strategy in {"three-way", None}


def _ast_resolution(path: str, base: str, ours: str, theirs: str) -> Resolution:
    result = ast_splice_file(path, base, ours, theirs)
    if not result.ok:
        return Resolution(
            text=None,
            strategy="ast-splice",
            unresolved=True,
            detail=result.unresolved or "AST splice failed",
            symbol_notes=tuple(result.notes),
        )
    primary = result.candidates[0]
    if not syntax_ok(path, primary):
        return Resolution(
            text=None,
            strategy="ast-splice",
            unresolved=True,
            detail=f"{path}: AST splice emitted invalid syntax",
            symbol_notes=tuple(result.notes),
        )
    extras = tuple(candidate for candidate in result.candidates[1:] if syntax_ok(path, candidate))
    collision_txt = ",".join(result.collisions) if result.collisions else "none"
    return Resolution(
        text=primary,
        strategy="ast-splice",
        unresolved=False,
        detail=(
            f"symbol-level splice via {result.backend}; "
            f"candidates={len(result.candidates)}; collisions={collision_txt}"
        ),
        alternatives=extras,
        symbol_notes=tuple(result.notes),
    )
