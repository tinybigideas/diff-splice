"""Parse unified diffs into structured file and hunk objects."""

from __future__ import annotations

import re
from pathlib import Path

from diff_splice.models import FileDiff, Hunk, HunkLine, LineKind, UnifiedDiff

_HUNK_HEADER = re.compile(
    r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: (.*))?$"
)
_DIFF_GIT = re.compile(r"^diff --git (.+) (.+)$")
_INDEX = re.compile(r"^index [0-9a-f]+\.\.[0-9a-f]+(?: (\d+))?$")


class DiffParseError(ValueError):
    """Raised when a unified diff cannot be parsed."""


def parse_unified_diff(text: str, *, source: str = "<memory>") -> UnifiedDiff:
    lines = text.splitlines(keepends=True)
    files: list[FileDiff] = []
    current: FileDiff | None = None
    current_hunk: Hunk | None = None
    hunk_index = 0
    i = 0

    def close_hunk() -> None:
        nonlocal current_hunk
        if current is not None and current_hunk is not None:
            current.hunks.append(current_hunk)
            current_hunk = None

    def close_file() -> None:
        nonlocal current, hunk_index
        close_hunk()
        if current is not None:
            files.append(current)
            current = None
            hunk_index = 0

    while i < len(lines):
        raw = lines[i]
        stripped = raw.rstrip("\n")

        if stripped.startswith("diff --git "):
            close_file()
            old_path, new_path = _parse_diff_git(stripped)
            current = FileDiff(old_path=old_path, new_path=new_path)
            i += 1
            continue

        if current is None:
            if stripped.startswith("--- "):
                current = FileDiff(old_path=None, new_path=None)
            else:
                i += 1
                continue

        if stripped.startswith("new file mode "):
            current.is_new = True
            current.new_mode = stripped.split()[-1]
            current.old_path = "/dev/null"
            i += 1
            continue
        if stripped.startswith("deleted file mode "):
            current.is_deleted = True
            current.old_mode = stripped.split()[-1]
            current.new_path = "/dev/null"
            i += 1
            continue
        if stripped.startswith("old mode "):
            current.old_mode = stripped.split()[-1]
            i += 1
            continue
        if stripped.startswith("new mode "):
            current.new_mode = stripped.split()[-1]
            i += 1
            continue
        if stripped.startswith("rename from "):
            current.is_rename = True
            current.old_path = stripped[len("rename from ") :]
            i += 1
            continue
        if stripped.startswith("rename to "):
            current.is_rename = True
            current.new_path = stripped[len("rename to ") :]
            i += 1
            continue
        if stripped.startswith("Binary files ") or stripped == "GIT binary patch":
            current.is_binary = True
            i += 1
            continue
        index_match = _INDEX.match(stripped)
        if index_match:
            mode = index_match.group(1)
            if mode:
                current.old_mode = current.old_mode or mode
                current.new_mode = current.new_mode or mode
            i += 1
            continue
        if stripped.startswith("--- "):
            current.old_path = _parse_marker_path(stripped[4:])
            if current.old_path == "/dev/null":
                current.is_new = True
            i += 1
            continue
        if stripped.startswith("+++ "):
            current.new_path = _parse_marker_path(stripped[4:])
            if current.new_path == "/dev/null":
                current.is_deleted = True
            i += 1
            continue

        hunk_match = _HUNK_HEADER.match(stripped)
        if hunk_match:
            close_hunk()
            old_start = int(hunk_match.group(1))
            old_count = int(hunk_match.group(2) or "1")
            new_start = int(hunk_match.group(3))
            new_count = int(hunk_match.group(4) or "1")
            section = hunk_match.group(5) or ""
            current_hunk = Hunk(
                old_start=old_start,
                old_count=old_count,
                new_start=new_start,
                new_count=new_count,
                section=section,
                index=hunk_index,
                path=current.path if current.old_path or current.new_path else "",
                candidate=source,
            )
            hunk_index += 1
            i += 1
            continue

        if current_hunk is not None:
            if stripped.startswith("\\"):
                if current_hunk.lines:
                    prev = current_hunk.lines[-1]
                    current_hunk.lines[-1] = HunkLine(
                        kind=prev.kind, text=prev.text, no_newline=True
                    )
                else:
                    current_hunk.lines.append(HunkLine(kind="\\", text="", no_newline=True))
                i += 1
                continue
            if raw[:1] in {" ", "+", "-"}:
                kind = raw[0]
                payload = raw[1:]
                payload_text = payload if payload.endswith("\n") else f"{payload}\n"
                current_hunk.lines.append(
                    HunkLine(kind=_as_kind(kind), text=payload_text)
                )
                i += 1
                continue
            if stripped == "":
                # Empty context line sometimes appears as a blank line.
                current_hunk.lines.append(HunkLine(kind=" ", text="\n"))
                i += 1
                continue
            close_hunk()
            continue

        i += 1

    close_file()
    if not files:
        raise DiffParseError(f"no file diffs found in {source}")
    for file_diff in files:
        if file_diff.is_binary:
            raise DiffParseError(f"binary diffs are not supported: {file_diff.path}")
        path = file_diff.path
        for hunk in file_diff.hunks:
            hunk.path = path
            hunk.candidate = source
    return UnifiedDiff(source=source, files=files, raw=text)


def parse_diff_file(path: Path) -> UnifiedDiff:
    return parse_unified_diff(path.read_text(encoding="utf-8"), source=path.name)


def _as_kind(kind: str) -> LineKind:
    if kind == " ":
        return " "
    if kind == "+":
        return "+"
    if kind == "-":
        return "-"
    raise DiffParseError(f"unexpected hunk line prefix: {kind!r}")


def _parse_diff_git(line: str) -> tuple[str, str]:
    match = _DIFF_GIT.match(line)
    if not match:
        raise DiffParseError(f"malformed diff --git header: {line}")
    left = _strip_ab_prefix(_unquote(match.group(1)))
    right = _strip_ab_prefix(_unquote(match.group(2)))
    return left, right


def _parse_marker_path(raw: str) -> str:
    token = raw.split("\t", 1)[0].strip()
    token = _unquote(token)
    if token == "/dev/null":
        return token
    return _strip_ab_prefix(token)


def _strip_ab_prefix(path: str) -> str:
    if path.startswith("a/") or path.startswith("b/"):
        return path[2:]
    return path


def _unquote(token: str) -> str:
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        inner = token[1:-1]
        return bytes(inner, "utf-8").decode("unicode_escape")
    return token
