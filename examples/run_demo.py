"""Live end-to-end demo: two small-gain diffs recombine into an ablated winner."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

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

TEST_FILE = '''\
from pipeline import calibration, feature_bonus, score

assert score() == feature_bonus() + calibration()
assert score() >= 0
'''

METRIC_FILE = "from pipeline import score\nprint(score())\n"
GUARD_FILE = '''\
from pathlib import Path
text = Path("pipeline.py").read_text(encoding="utf-8")
raise SystemExit(0 if "NOISE" in text else 1)
'''


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "diff-splice"
    env["GIT_AUTHOR_EMAIL"] = "diff-splice@example.invalid"
    env["GIT_COMMITTER_NAME"] = "diff-splice"
    env["GIT_COMMITTER_EMAIL"] = "diff-splice@example.invalid"
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        text=True,
        capture_output=True,
        env=env,
    )


def write_base_project(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "diff-splice")
    git(repo, "config", "user.email", "diff-splice@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "pipeline.py").write_text(BASE_PIPELINE, encoding="utf-8")
    (repo / "test_pipeline.py").write_text(TEST_FILE, encoding="utf-8")
    (repo / "metric.py").write_text(METRIC_FILE, encoding="utf-8")
    (repo / "guard.py").write_text(GUARD_FILE, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "base")
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def make_parent_diff(repo: Path, content: str, dest: Path) -> None:
    (repo / "pipeline.py").write_text(content, encoding="utf-8")
    dest.write_text(git(repo, "diff", "--no-ext-diff", "HEAD").stdout, encoding="utf-8")
    git(repo, "checkout", "--", ".")


def run_module(cmd: list[str], *, cwd: Path) -> None:
    print("+", " ".join(cmd), flush=True)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC) + (f":{env['PYTHONPATH']}" if env.get("PYTHONPATH") else "")
    result = subprocess.run(cmd, cwd=cwd, check=False, text=True, capture_output=True, env=env)
    if result.stdout:
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n")
    if result.stderr:
        print(result.stderr, end="" if result.stderr.endswith("\n") else "\n")
    if result.returncode != 0:
        raise SystemExit(result.returncode)


def main() -> int:
    work = Path(tempfile.mkdtemp(prefix="diff-splice-demo-"))
    try:
        repo = work / "repo"
        base = write_base_project(repo)
        bank = work / "small-gains"
        bank.mkdir()
        make_parent_diff(repo, FEATURE_PLUS_NOISE, bank / "feature.diff")
        make_parent_diff(repo, CALIBRATION_PIPELINE, bank / "calibration.diff")
        out = work / "out"
        python = sys.executable

        print("== inspect ==")
        run_module(
            [
                python,
                "-m",
                "diff_splice",
                "inspect",
                str(bank / "feature.diff"),
                str(bank / "calibration.diff"),
            ],
            cwd=repo,
        )

        print("== evolve ==")
        run_module(
            [
                python,
                "-m",
                "diff_splice",
                "evolve",
                "--repo",
                str(repo),
                "--base",
                base,
                "--diffs-dir",
                str(bank),
                "--test-cmd",
                "python3 test_pipeline.py",
                "--metric-cmd",
                "python3 metric.py",
                "--metric-direction",
                "higher",
                "--guard-cmd",
                "python3 guard.py",
                "--out",
                str(out),
            ],
            cwd=repo,
        )
        ledger = json.loads((out / "ledger.json").read_text(encoding="utf-8"))
        winner = (out / "winner.diff").read_text(encoding="utf-8")
        print("== ledger winner ==")
        print(f"label={ledger['winner_label']} metric={ledger['winner_metric']}")
        print("== winner.diff ==")
        print(winner)
        if ledger["winner_metric"] != 15:
            raise SystemExit(f"expected winning metric 15, got {ledger['winner_metric']}")
        if "return 10" not in winner or "return 5" not in winner:
            raise SystemExit("winner diff is missing a signal hunk")
        if "dead-weight" in winner:
            raise SystemExit("ablation failed to drop the noisy hunk")
        print("DEMO OK: hybrid metric 15 with noisy hunk ablated")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
