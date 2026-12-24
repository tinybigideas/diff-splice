"""Hunk application and emit tests."""

from __future__ import annotations

from diff_splice.apply import apply_hunks, apply_unified_diff, emit_unified_diff
from diff_splice.parser import parse_unified_diff

BASE = "alpha\nbeta\ngamma\n"


def test_apply_replacement() -> None:
    diff = parse_unified_diff(
        """\
--- a/f.txt
+++ b/f.txt
@@ -1,3 +1,3 @@
 alpha
-beta
+BETA
 gamma
""",
        source="x.diff",
    )
    result = apply_hunks(BASE, diff.files[0].hunks)
    assert result == "alpha\nBETA\ngamma\n"


def test_round_trip_emit() -> None:
    new = "alpha\nBETA\ngamma\n"
    patch = emit_unified_diff({"f.txt": BASE}, {"f.txt": new})
    parsed = parse_unified_diff(patch, source="round.diff")
    applied = apply_unified_diff({"f.txt": BASE}, parsed)
    assert applied["f.txt"] == new
