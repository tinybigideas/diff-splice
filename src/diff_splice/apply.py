"""Apply parsed hunks to file text and emit unified diffs."""

from __future__ import annotations

import difflib
from collections.abc import Mapping

from diff_splice.models import FileDiff, Hunk, UnifiedDiff
from diff_splice.textops import TextFile


class ApplyError(ValueError):
    """Raised when a hunk cannot be applied to the supplied base text."""


def apply_hunks(base_text: str, hunks: list[Hunk]) -> str:
    document = TextFile.from_text(base_text)
    lines = list(document.lines)
    ends_with_newline = document.ends_with_newline if document.lines else True
    ordered = sorted(hunks, key=lambda hunk: (_apply_index(hunk), hunk.index), reverse=True)
    for hunk in ordered:
        lines, ends_with_newline = _apply_one(lines, ends_with_newline, hunk)
    result = TextFile(lines=tuple(lines), ends_with_newline=ends_with_newline if lines else False)
    return result.to_text()


def apply_file_diff(base_text: str | None, file_diff: FileDiff) -> str | None:
    if file_diff.is_deleted:
        return None
    start = "" if base_text is None or file_diff.is_new else base_text
    if not file_diff.hunks:
        return start
    return apply_hunks(start, file_diff.hunks)


def apply_unified_diff(
    base_files: Mapping[str, str], diff: UnifiedDiff
) -> dict[str, str | None]:
    updated: dict[str, str | None] = dict(base_files)
    for file_diff in diff.files:
        path = file_diff.path
        current = None if file_diff.is_new else updated.get(path)
        if current is None and not file_diff.is_new and path not in updated:
            current = ""
        updated[path] = apply_file_diff(current, file_diff)
        if file_diff.is_rename and file_diff.old_path and file_diff.old_path != path:
            updated[file_diff.old_path] = None
    return updated


def emit_unified_diff(
    base_files: Mapping[str, str],
    new_files: Mapping[str, str | None],
    *,
    source: str = "spliced",
    context: int = 3,
) -> str:
    paths = sorted(set(base_files) | set(new_files))
    chunks: list[str] = []
    for path in paths:
        old = base_files.get(path)
        new = new_files.get(path, old)
        if old == new:
            continue
        chunks.append(_emit_file(path, old, new, context=context))
    return "".join(chunks)


def diff_from_states(
    base_files: Mapping[str, str],
    new_files: Mapping[str, str | None],
    *,
    source: str = "spliced",
    context: int = 3,
) -> UnifiedDiff:
    from diff_splice.parser import parse_unified_diff

    text = emit_unified_diff(base_files, new_files, source=source, context=context)
    if not text.strip():
        return UnifiedDiff(source=source, files=[], raw="")
    return parse_unified_diff(text, source=source)


def _apply_index(hunk: Hunk) -> int:
    if hunk.old_count == 0:
        return hunk.old_start
    return hunk.old_start - 1


def _apply_one(
    lines: list[str], ends_with_newline: bool, hunk: Hunk
) -> tuple[list[str], bool]:
    start = _apply_index(hunk)
    old = hunk.old_lines()
    new = hunk.new_lines()
    end = start + hunk.old_count
    actual = lines[start:end]
    if [_strip_nl(item) for item in actual] != [_strip_nl(item) for item in old]:
        raise ApplyError(
            f"hunk context mismatch in {hunk.path or '<unknown>'} at {hunk.header}: "
            f"expected {old!r}, found {actual!r}"
        )
    replacement = [_ensure_nl(item) for item in new]
    updated = lines[:start] + replacement + lines[end:]
    new_ends = ends_with_newline
    if hunk.lines:
        last_content = next(
            (line for line in reversed(hunk.lines) if line.kind != "\\"),
            None,
        )
        if last_content is not None and last_content.kind in {" ", "+"}:
            # If this hunk writes the last line of the file, honour its newline flag.
            if start + len(replacement) == len(updated):
                new_ends = not last_content.no_newline
        elif last_content is not None and last_content.kind == "-" and not updated:
            new_ends = False
    if not updated:
        new_ends = False
    return updated, new_ends


def _emit_file(path: str, old: str | None, new: str | None, *, context: int = 3) -> str:
    old_lines = [] if old is None else TextFile.from_text(old).to_text().splitlines(keepends=True)
    new_lines = [] if new is None else TextFile.from_text(new).to_text().splitlines(keepends=True)
    if old is not None and old != "" and not old.endswith("\n") and old_lines:
        old_lines[-1] = old_lines[-1].rstrip("\n")
    if new is not None and new != "" and not new.endswith("\n") and new_lines:
        new_lines[-1] = new_lines[-1].rstrip("\n")
    from_file = "/dev/null" if old is None else f"a/{path}"
    to_file = "/dev/null" if new is None else f"b/{path}"
    header = [f"diff --git a/{path} b/{path}\n"]
    if old is None:
        header.append("new file mode 100644\n")
    elif new is None:
        header.append("deleted file mode 100644\n")
    diff_lines = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=from_file,
            tofile=to_file,
            lineterm="\n",
            n=context,
        )
    )
    rendered: list[str] = []
    for line in diff_lines:
        if line.endswith("\n"):
            rendered.append(line)
        else:
            rendered.append(f"{line}\n")
            rendered.append("\\ No newline at end of file\n")
    return "".join(header + rendered)


def _strip_nl(text: str) -> str:
    return text[:-1] if text.endswith("\n") else text


def _ensure_nl(text: str) -> str:
    return text if text.endswith("\n") else f"{text}\n"
