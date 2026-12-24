"""Frozen-path checks for candidate diffs."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path


class ProtectedPathError(ValueError):
    """Raised when a diff touches a frozen path."""


def normalise_protect(paths: Iterable[str]) -> tuple[str, ...]:
    cleaned: list[str] = []
    for raw in paths:
        item = raw.strip().lstrip("./")
        if item:
            cleaned.append(item.rstrip("/"))
    return tuple(sorted(set(cleaned)))


def path_is_protected(path: str, protected: Iterable[str]) -> bool:
    candidate = path.lstrip("./")
    for rule in protected:
        if candidate == rule or candidate.startswith(f"{rule}/"):
            return True
        if Path(candidate).match(rule):
            return True
    return False


def touched_protected_paths(paths: Iterable[str], protected: Iterable[str]) -> list[str]:
    rules = tuple(protected)
    hits = [path for path in paths if path_is_protected(path, rules)]
    return sorted(set(hits))


def assert_unprotected(paths: Iterable[str], protected: Iterable[str]) -> None:
    hits = touched_protected_paths(paths, protected)
    if hits:
        joined = ", ".join(hits)
        raise ProtectedPathError(f"diff touches protected path(s): {joined}")
