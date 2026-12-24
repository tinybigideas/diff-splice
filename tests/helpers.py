"""Fixture project used by integration tests and the live demo."""

from __future__ import annotations

from pathlib import Path

from tests.conftest import commit_all, git, init_repo, write_diff_against_head

BASE_PIPELINE = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "keep-me"


def feature_bonus() -> int:
    return 0


def calibration() -> int:
    return 0


def score() -> int:
    return feature_bonus() + calibration()
'''

FEATURE_PIPELINE = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "keep-me"


def feature_bonus() -> int:
    return 10


def calibration() -> int:
    return 0


def score() -> int:
    return feature_bonus() + calibration()
'''

FEATURE_PLUS_NOISE = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "dead-weight"


def feature_bonus() -> int:
    return 10


def calibration() -> int:
    return 0


def score() -> int:
    return feature_bonus() + calibration()
'''

CALIBRATION_PIPELINE = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "keep-me"


def feature_bonus() -> int:
    return 0


def calibration() -> int:
    return 5


def score() -> int:
    return feature_bonus() + calibration()
'''

OVERLAP_A = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "keep-me"


def feature_bonus() -> int:
    return 10


def calibration() -> int:
    return 0


def score() -> int:
    return feature_bonus() + calibration()
'''

OVERLAP_B = '''\
"""Tiny scoring pipeline with two independent improvement sites."""

NOISE = "keep-me"


def feature_bonus() -> int:
    return 7


def calibration() -> int:
    return 0


def score() -> int:
    return feature_bonus() + calibration()
'''

TEST_FILE = '''\
from pipeline import calibration, feature_bonus, score


def test_score_matches_parts() -> None:
    assert score() == feature_bonus() + calibration()


def test_non_negative() -> None:
    assert score() >= 0


if __name__ == "__main__":
    test_score_matches_parts()
    test_non_negative()
'''

METRIC_FILE = '''\
from pipeline import score

print(score())
'''

GUARD_FILE = '''\
from pathlib import Path

text = Path("pipeline.py").read_text(encoding="utf-8")
raise SystemExit(0 if "NOISE" in text else 1)
'''


def write_base_project(repo: Path) -> str:
    init_repo(repo)
    (repo / "pipeline.py").write_text(BASE_PIPELINE, encoding="utf-8")
    (repo / "test_pipeline.py").write_text(TEST_FILE, encoding="utf-8")
    (repo / "metric.py").write_text(METRIC_FILE, encoding="utf-8")
    (repo / "guard.py").write_text(GUARD_FILE, encoding="utf-8")
    (repo / "FROZEN.txt").write_text("do not touch\n", encoding="utf-8")
    return commit_all(repo, "base")


def make_parent_diff(repo: Path, content: str, dest: Path, filename: str = "pipeline.py") -> str:
    (repo / filename).write_text(content, encoding="utf-8")
    return write_diff_against_head(repo, dest)


def restore_base(repo: Path) -> None:
    git(repo, "checkout", "--", ".")
    git(repo, "clean", "-fd")
