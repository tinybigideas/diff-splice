"""Unit tests for the unified diff parser."""

from __future__ import annotations

from diff_splice.parser import DiffParseError, parse_unified_diff

SAMPLE = """\
diff --git a/pipeline.py b/pipeline.py
index 1111111..2222222 100644
--- a/pipeline.py
+++ b/pipeline.py
@@ -6,3 +6,3 @@ def feature_bonus() -> int:
 def feature_bonus() -> int:
-    return 0
+    return 10
 
"""


def test_parse_single_hunk() -> None:
    diff = parse_unified_diff(SAMPLE, source="feature.diff")
    assert len(diff.files) == 1
    file_diff = diff.files[0]
    assert file_diff.path == "pipeline.py"
    assert len(file_diff.hunks) == 1
    hunk = file_diff.hunks[0]
    assert hunk.old_start == 6
    assert hunk.candidate == "feature.diff"
    assert any(line.kind == "+" and "return 10" in line.text for line in hunk.lines)


def test_parse_new_file() -> None:
    text = """\
diff --git a/extra.py b/extra.py
new file mode 100644
--- /dev/null
+++ b/extra.py
@@ -0,0 +1,2 @@
+hello
+world
"""
    diff = parse_unified_diff(text, source="new.diff")
    assert diff.files[0].is_new
    assert diff.files[0].path == "extra.py"
    assert diff.files[0].hunks[0].new_count == 2


def test_parse_omitted_counts() -> None:
    text = """\
--- a/a.py
+++ b/a.py
@@ -3 +3 @@
-old
+new
"""
    diff = parse_unified_diff(text, source="one.diff")
    hunk = diff.files[0].hunks[0]
    assert hunk.old_count == 1
    assert hunk.new_count == 1


def test_reject_empty() -> None:
    try:
        parse_unified_diff("not a diff\n", source="bad.diff")
    except DiffParseError:
        return
    raise AssertionError("expected DiffParseError")


def test_changed_span_ignores_context() -> None:
    diff = parse_unified_diff(SAMPLE, source="feature.diff")
    intervals = diff.files[0].hunks[0].changed_old_intervals()
    # The deleted line is the `return 0` line, not the surrounding context.
    assert intervals == [(intervals[0][0], intervals[0][0] + 1)]
