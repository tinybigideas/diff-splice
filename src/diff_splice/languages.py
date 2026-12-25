"""Language detection for AST-aware splicing."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

AstLanguage = Literal["javascript", "typescript", "tsx", "python"]

_SUFFIX_LANGUAGE: dict[str, AstLanguage] = {
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".py": "python",
}

AST_SUFFIXES = frozenset(_SUFFIX_LANGUAGE)


def language_for_path(path: str) -> AstLanguage | None:
    """Return the AST language for ``path``, or ``None`` if unsupported."""
    return _SUFFIX_LANGUAGE.get(Path(path).suffix.lower())


def ast_supported(path: str) -> bool:
    return language_for_path(path) is not None
