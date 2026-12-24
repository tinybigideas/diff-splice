"""Hunk-pair classification tests."""

from __future__ import annotations

from diff_splice.hunk_graph import classify_spans, inspect_diffs
from diff_splice.models import HunkRelation
from diff_splice.parser import parse_unified_diff


def test_classify_disjoint_adjacent_overlapping() -> None:
    assert classify_spans((0, 2), (5, 7)) is HunkRelation.DISJOINT
    assert classify_spans((0, 2), (2, 4)) is HunkRelation.ADJACENT
    assert classify_spans((0, 3), (2, 5)) is HunkRelation.OVERLAPPING
    assert classify_spans((4, 4), (4, 4)) is HunkRelation.OVERLAPPING
    assert classify_spans((4, 4), (4, 6)) is HunkRelation.ADJACENT
    assert classify_spans((5, 5), (4, 6)) is HunkRelation.OVERLAPPING


def test_inspect_two_candidates_disjoint_files() -> None:
    left = parse_unified_diff(
        """\
diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,1 +1,1 @@
-a
+A
""",
        source="left.diff",
    )
    right = parse_unified_diff(
        """\
diff --git a/b.py b/b.py
--- a/b.py
+++ b/b.py
@@ -1,1 +1,1 @@
-b
+B
""",
        source="right.diff",
    )
    graph = inspect_diffs([left, right])
    assert graph.files == ["a.py", "b.py"]
    assert graph.pairs == []
    text = graph.render_text()
    assert "left.diff" in text
    assert "disjoint=0" in text


def test_inspect_overlapping_same_file() -> None:
    left = parse_unified_diff(
        """\
diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,3 +1,3 @@
 one
-two
+TWO
 three
""",
        source="left.diff",
    )
    right = parse_unified_diff(
        """\
diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,3 +1,3 @@
 one
-two
+2
 three
""",
        source="right.diff",
    )
    graph = inspect_diffs([left, right])
    assert graph.counts()["overlapping"] == 1
    assert "overlapping" in graph.render_text()
    payload = graph.as_dict()
    counts = payload["counts"]
    assert isinstance(counts, dict)
    assert counts["overlapping"] == 1
