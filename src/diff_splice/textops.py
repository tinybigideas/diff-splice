"""Line-oriented text helpers used by apply, merge, and emit."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TextFile:
    lines: tuple[str, ...]
    ends_with_newline: bool

    @classmethod
    def from_text(cls, text: str) -> TextFile:
        if text == "":
            return cls(lines=(), ends_with_newline=False)
        ends = text.endswith("\n")
        raw_lines = text.splitlines(keepends=True)
        normalised = tuple(_ensure_newline(line) for line in raw_lines)
        return cls(lines=normalised, ends_with_newline=ends)

    def to_text(self) -> str:
        if not self.lines:
            return ""
        body = "".join(self.lines)
        if not self.ends_with_newline and body.endswith("\n"):
            return body[:-1]
        return body


def _ensure_newline(line: str) -> str:
    if line.endswith("\n"):
        return line
    return f"{line}\n"


def split_keepends(text: str) -> list[str]:
    return list(TextFile.from_text(text).lines)
