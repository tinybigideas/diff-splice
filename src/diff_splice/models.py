"""Structured unified-diff objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

LineKind = Literal[" ", "+", "-", "\\"]


class HunkRelation(StrEnum):
    """How two hunks from different candidates interact on the same base file."""

    DISJOINT = "disjoint"
    ADJACENT = "adjacent"
    OVERLAPPING = "overlapping"


@dataclass(frozen=True)
class HunkLine:
    kind: LineKind
    text: str
    no_newline: bool = False

    def render(self) -> str:
        if self.kind == "\\":
            return "\\ No newline at end of file\n"
        suffix = "" if self.text.endswith("\n") else "\n"
        rendered = f"{self.kind}{self.text}{suffix}"
        if self.no_newline:
            rendered += "\\ No newline at end of file\n"
        return rendered


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    section: str
    lines: list[HunkLine] = field(default_factory=list)
    index: int = 0
    path: str = ""
    candidate: str = ""

    @property
    def hunk_id(self) -> str:
        label = self.candidate or "diff"
        return f"{label}:{self.path}:{self.index}"

    @property
    def header(self) -> str:
        old = _format_range(self.old_start, self.old_count)
        new = _format_range(self.new_start, self.new_count)
        extra = f" {self.section}" if self.section else ""
        return f"@@ -{old} +{new} @@{extra}"

    def old_lines(self) -> list[str]:
        return [line.text for line in self.lines if line.kind in {" ", "-"}]

    def new_lines(self) -> list[str]:
        return [line.text for line in self.lines if line.kind in {" ", "+"}]

    def changed_old_intervals(self) -> list[tuple[int, int]]:
        """Contiguous half-open 0-indexed edit intervals, ignoring context.

        Pure insertions occupy a degenerate interval at the insertion index.
        """
        if self.old_count == 0:
            return [(self.old_start, self.old_start)]
        cursor = self.old_start - 1
        deleted: list[int] = []
        inserts: list[int] = []
        for line in self.lines:
            if line.kind == "\\":
                continue
            if line.kind == " ":
                cursor += 1
            elif line.kind == "-":
                deleted.append(cursor)
                cursor += 1
            elif line.kind == "+":
                inserts.append(cursor)
        intervals = _contiguous_intervals(deleted)
        for point in inserts:
            if not any(start <= point <= end for start, end in intervals):
                intervals.append((point, point))
        if intervals:
            return sorted(intervals)
        start = self.old_start - 1
        return [(start, start + self.old_count)]

    def changed_old_span(self) -> tuple[int, int]:
        """Bounding half-open span covering every edit interval."""
        intervals = self.changed_old_intervals()
        return (min(item[0] for item in intervals), max(item[1] for item in intervals))

    def render(self) -> str:
        body = "".join(line.render() for line in self.lines)
        return f"{self.header}\n{body}"


def _contiguous_intervals(indices: list[int]) -> list[tuple[int, int]]:
    if not indices:
        return []
    ordered = sorted(set(indices))
    intervals: list[tuple[int, int]] = []
    start = ordered[0]
    prev = ordered[0]
    for index in ordered[1:]:
        if index == prev + 1:
            prev = index
            continue
        intervals.append((start, prev + 1))
        start = index
        prev = index
    intervals.append((start, prev + 1))
    return intervals


def _format_range(start: int, count: int) -> str:
    if count == 1:
        return str(start)
    return f"{start},{count}"


@dataclass
class FileDiff:
    old_path: str | None
    new_path: str | None
    hunks: list[Hunk] = field(default_factory=list)
    is_new: bool = False
    is_deleted: bool = False
    is_rename: bool = False
    is_binary: bool = False
    old_mode: str | None = None
    new_mode: str | None = None

    @property
    def path(self) -> str:
        if self.new_path and self.new_path != "/dev/null":
            return self.new_path
        if self.old_path and self.old_path != "/dev/null":
            return self.old_path
        raise ValueError("file diff has no usable path")

    def render(self) -> str:
        old = self.old_path or "/dev/null"
        new = self.new_path or "/dev/null"
        git_old = old if old == "/dev/null" else f"a/{old}"
        git_new = new if new == "/dev/null" else f"b/{new}"
        parts = [f"diff --git {git_old} {git_new}\n"]
        if self.is_new and self.new_mode:
            parts.append(f"new file mode {self.new_mode}\n")
        elif self.is_deleted and self.old_mode:
            parts.append(f"deleted file mode {self.old_mode}\n")
        elif self.old_mode and self.new_mode and self.old_mode != self.new_mode:
            parts.append(f"old mode {self.old_mode}\n")
            parts.append(f"new mode {self.new_mode}\n")
        if self.is_rename and self.old_path and self.new_path:
            parts.append(f"rename from {self.old_path}\n")
            parts.append(f"rename to {self.new_path}\n")
        minus = "/dev/null" if self.is_new or old == "/dev/null" else f"a/{old}"
        plus = "/dev/null" if self.is_deleted or new == "/dev/null" else f"b/{new}"
        parts.append(f"--- {minus}\n")
        parts.append(f"+++ {plus}\n")
        for hunk in self.hunks:
            parts.append(hunk.render())
        return "".join(parts)


@dataclass
class UnifiedDiff:
    source: str
    files: list[FileDiff] = field(default_factory=list)
    raw: str = ""

    def paths(self) -> list[str]:
        return [item.path for item in self.files]

    def hunks(self) -> list[Hunk]:
        collected: list[Hunk] = []
        for file_diff in self.files:
            collected.extend(file_diff.hunks)
        return collected

    def render(self) -> str:
        return "".join(file_diff.render() for file_diff in self.files)

    def file_map(self) -> dict[str, FileDiff]:
        return {item.path: item for item in self.files}
