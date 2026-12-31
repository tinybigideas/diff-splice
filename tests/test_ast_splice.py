"""Unit tests for symbol extraction and AST-aware splicing."""

from __future__ import annotations

from pathlib import Path

import pytest

from diff_splice.ast_splice import ast_splice_file
from diff_splice.gitops import merge_file_text
from diff_splice.symbols import parse_symbols, syntax_ok
from tests.js_helpers import BASE_CONFIDENCE, PARENT_A_CONFIDENCE, PARENT_B_CONFIDENCE

PYTHON_BASE = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "keep-me"


def feature_bonus() -> int:
    return 0


def calibration() -> int:
    return 0


def score() -> int:
    return feature_bonus() + calibration()
'''

PYTHON_A = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "keep-me"


def feature_bonus() -> int:
    return 10


def calibration() -> int:
    return 0


def score() -> int:
    return feature_bonus() + calibration()


def bonus() -> int:
    return 1
'''

PYTHON_B = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "keep-me"


def feature_bonus() -> int:
    return 0


def calibration() -> int:
    return 5


def score() -> int:
    return feature_bonus() + calibration()


def penalty() -> int:
    return 1
'''

TS_BASE = """\
export function featureBonus(): number {
  return 0;
}

export function calibration(): number {
  return 0;
}

export function score(): number {
  return featureBonus() + calibration();
}
"""

TS_A = """\
export function featureBonus(): number {
  return 10;
}

export function calibration(): number {
  return 0;
}

export function score(): number {
  return featureBonus() + calibration();
}

export function bonus(): number {
  return 1;
}
"""

TS_B = """\
export function featureBonus(): number {
  return 0;
}

export function calibration(): number {
  return 5;
}

export function score(): number {
  return featureBonus() + calibration();
}

export function penalty(): number {
  return 1;
}
"""


def test_js_symbol_keys_and_round_trip() -> None:
    parsed = parse_symbols("confidence.js", BASE_CONFIDENCE)
    assert parsed.render() == BASE_CONFIDENCE
    keys = [symbol.key for symbol in parsed.symbols]
    assert "function:confidence" in keys
    assert "function:calibrate" in keys
    assert "export:module.exports" in keys


def test_python_symbol_keys_and_round_trip() -> None:
    parsed = parse_symbols("pipeline.py", PYTHON_BASE)
    assert parsed.render() == PYTHON_BASE
    keys = [symbol.key for symbol in parsed.symbols]
    assert "function:feature_bonus" in keys
    assert "binding:NOISE" in keys


def test_typescript_symbol_keys_and_round_trip() -> None:
    parsed = parse_symbols("pipeline.ts", TS_BASE)
    assert parsed.render() == TS_BASE
    keys = [symbol.key for symbol in parsed.symbols]
    assert "function:featureBonus" in keys
    assert "function:calibration" in keys


def test_js_three_way_conflicts_but_ast_splice_combines_helpers() -> None:
    _merged, conflicts = merge_file_text(BASE_CONFIDENCE, PARENT_A_CONFIDENCE, PARENT_B_CONFIDENCE)
    assert conflicts >= 1
    result = ast_splice_file(
        "confidence.js", BASE_CONFIDENCE, PARENT_A_CONFIDENCE, PARENT_B_CONFIDENCE
    )
    assert result.ok
    hybrid = result.candidates[0]
    assert syntax_ok("confidence.js", hybrid)
    assert "raw * 1.25" in hybrid
    assert "raw * 1.1" in hybrid
    assert "function lift" in hybrid
    assert "function dampen" in hybrid
    assert "<<<<<<<" not in hybrid


def test_python_ast_splice_combines_distinct_functions() -> None:
    _merged, conflicts = merge_file_text(PYTHON_BASE, PYTHON_A, PYTHON_B)
    assert conflicts >= 1
    result = ast_splice_file("pipeline.py", PYTHON_BASE, PYTHON_A, PYTHON_B)
    assert result.ok
    hybrid = result.candidates[0]
    assert syntax_ok("pipeline.py", hybrid)
    assert "return 10" in hybrid
    assert "return 5" in hybrid
    assert "def bonus" in hybrid
    assert "def penalty" in hybrid


def test_python_stdlib_fallback_without_tree_sitter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("diff_splice.symbols._load_language", lambda _language: None)
    parsed = parse_symbols("pipeline.py", PYTHON_BASE)
    assert parsed.backend == "python-ast"
    assert parsed.render() == PYTHON_BASE
    result = ast_splice_file("pipeline.py", PYTHON_BASE, PYTHON_A, PYTHON_B)
    assert result.ok
    assert result.backend == "python-ast"
    assert "return 10" in result.candidates[0]
    assert "return 5" in result.candidates[0]


def test_typescript_ast_splice_combines_distinct_functions() -> None:
    _merged, conflicts = merge_file_text(TS_BASE, TS_A, TS_B)
    assert conflicts >= 1
    result = ast_splice_file("pipeline.ts", TS_BASE, TS_A, TS_B)
    assert result.ok
    hybrid = result.candidates[0]
    assert syntax_ok("pipeline.ts", hybrid)
    assert "return 10" in hybrid
    assert "return 5" in hybrid
    assert "function bonus" in hybrid
    assert "function penalty" in hybrid


def test_same_symbol_collision_emits_bounded_candidates() -> None:
    ours = BASE_CONFIDENCE.replace(
        "raw * 1.0;\n  const shifted = scaled + 0.0;",
        "raw * 1.4;\n  const shifted = scaled + 0.08;",
        1,
    )
    theirs = BASE_CONFIDENCE.replace(
        "function confidence(raw) {\n  const scaled = raw * 1.0;",
        "function confidence(raw) {\n  const scaled = raw * 0.5;",
        1,
    )
    result = ast_splice_file("confidence.js", BASE_CONFIDENCE, ours, theirs)
    assert result.ok
    assert "function:confidence" in result.collisions
    assert 1 <= len(result.candidates) <= 8
    bodies = "\n".join(result.candidates)
    assert "raw * 1.4" in bodies
    assert "raw * 0.5" in bodies
    for candidate in result.candidates:
        assert syntax_ok("confidence.js", candidate)


def test_syntax_error_safety_never_emits_broken_hybrid() -> None:
    broken = "function confidence( {\n  return 1;\n}\n"
    result = ast_splice_file("confidence.js", BASE_CONFIDENCE, PARENT_A_CONFIDENCE, broken)
    assert not result.ok
    assert result.candidates == []
    assert result.unresolved is not None
    assert not syntax_ok("confidence.js", broken)


def test_python_syntax_error_safety() -> None:
    broken = "def feature_bonus(:\n    return 1\n"
    result = ast_splice_file("pipeline.py", PYTHON_BASE, PYTHON_A, broken)
    assert not result.ok
    assert result.candidates == []


def test_tsx_round_trip(tmp_path: Path) -> None:
    source = (
        'import React from "react";\n'
        "export const App = () => <div>hi</div>;\n"
        "export function score(): number { return 1; }\n"
    )
    parsed = parse_symbols("app.tsx", source)
    assert parsed.render() == source
    target = tmp_path / "app.tsx"
    target.write_text(parsed.render(), encoding="utf-8")
    assert target.read_text(encoding="utf-8") == source
