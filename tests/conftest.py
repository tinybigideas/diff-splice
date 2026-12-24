"""Shared git-repo fixtures for unit and integration tests."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "diff-splice"
    env["GIT_AUTHOR_EMAIL"] = "diff-splice@example.invalid"
    env["GIT_COMMITTER_NAME"] = "diff-splice"
    env["GIT_COMMITTER_EMAIL"] = "diff-splice@example.invalid"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=check,
        text=True,
        capture_output=True,
        env=env,
    )


def init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "diff-splice")
    git(repo, "config", "user.email", "diff-splice@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")


def commit_all(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def write_diff_against_head(repo: Path, destination: Path) -> str:
    patch = git(repo, "diff", "--no-ext-diff", "HEAD").stdout
    destination.write_text(patch, encoding="utf-8")
    git(repo, "checkout", "--", ".")
    git(repo, "clean", "-fd")
    return patch


@pytest.fixture
def repo_dir(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    init_repo(repo)
    return repo
