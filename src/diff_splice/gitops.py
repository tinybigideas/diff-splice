"""Git helpers: base snapshots, patch application, and isolated worktrees."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path


class GitError(RuntimeError):
    """Raised when a git command fails."""


def run_git(
    repo: Path,
    args: list[str],
    *,
    check: bool = True,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=False,
        text=True,
        input=input_text,
        capture_output=True,
    )
    if check and result.returncode != 0:
        raise GitError(
            f"git {' '.join(args)} failed ({result.returncode}): {result.stderr.strip()}"
        )
    return result


def resolve_repo(path: Path | None = None) -> Path:
    start = path or Path.cwd()
    result = run_git(start, ["rev-parse", "--show-toplevel"])
    return Path(result.stdout.strip())


def resolve_commit(repo: Path, rev: str) -> str:
    result = run_git(repo, ["rev-parse", "--verify", f"{rev}^{{commit}}"])
    return result.stdout.strip()


def list_files_at(repo: Path, commit: str) -> list[str]:
    result = run_git(repo, ["ls-tree", "-r", "--name-only", commit])
    return [line for line in result.stdout.splitlines() if line]


def read_file_at(repo: Path, commit: str, path: str) -> str | None:
    result = run_git(repo, ["show", f"{commit}:{path}"], check=False)
    if result.returncode != 0:
        return None
    return result.stdout


def snapshot_files(repo: Path, commit: str, paths: list[str] | None = None) -> dict[str, str]:
    selected = paths if paths is not None else list_files_at(repo, commit)
    files: dict[str, str] = {}
    for path in selected:
        content = read_file_at(repo, commit, path)
        if content is not None:
            files[path] = content
    return files


def apply_patch(worktree: Path, patch_text: str) -> None:
    if not patch_text.strip():
        return
    result = run_git(
        worktree,
        ["apply", "--whitespace=nowarn", "-"],
        check=False,
        input_text=patch_text,
    )
    if result.returncode != 0:
        raise GitError(f"git apply failed: {result.stderr.strip() or result.stdout.strip()}")


def write_tree_files(worktree: Path, files: Mapping[str, str | None]) -> None:
    for path, content in files.items():
        target = worktree / path
        if content is None:
            if target.exists():
                target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


@contextmanager
def isolated_worktree(repo: Path, commit: str) -> Iterator[Path]:
    parent = Path(tempfile.mkdtemp(prefix="diff-splice-wt-"))
    worktree = parent / "tree"
    try:
        run_git(repo, ["worktree", "add", "--detach", str(worktree), commit])
        yield worktree
    finally:
        run_git(repo, ["worktree", "remove", "--force", str(worktree)], check=False)
        shutil.rmtree(parent, ignore_errors=True)
        run_git(repo, ["worktree", "prune"], check=False)


def merge_file_text(base: str, ours: str, theirs: str) -> tuple[str, int]:
    """Three-way merge using ``git merge-file``. Returns (text, conflict_count)."""
    tmp = Path(tempfile.mkdtemp(prefix="diff-splice-merge-"))
    try:
        ours_path = tmp / "ours"
        base_path = tmp / "base"
        theirs_path = tmp / "theirs"
        ours_path.write_text(ours, encoding="utf-8")
        base_path.write_text(base, encoding="utf-8")
        theirs_path.write_text(theirs, encoding="utf-8")
        result = subprocess.run(
            ["git", "merge-file", "-p", str(ours_path), str(base_path), str(theirs_path)],
            check=False,
            capture_output=True,
        )
        text = result.stdout.decode("utf-8")
        if result.returncode < 0:
            raise GitError(result.stderr.decode("utf-8"))
        return text, result.returncode
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def ensure_git_identity(repo: Path) -> None:
    """Set a local identity when the fixture repo has none (tests/demo)."""
    email = run_git(repo, ["config", "--get", "user.email"], check=False)
    if email.returncode != 0 or not email.stdout.strip():
        run_git(repo, ["config", "user.email", "diff-splice@example.invalid"])
        run_git(repo, ["config", "user.name", "diff-splice"])
    # Avoid leaking host excludes into fixture operations.
    os.environ.setdefault("GIT_CONFIG_NOSYSTEM", "1")
