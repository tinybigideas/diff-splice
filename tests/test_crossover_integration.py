"""Git-worktree integration tests for crossover."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from diff_splice.crossover import crossover_diffs
from diff_splice.evaluate import EvalConfig
from diff_splice.hunk_graph import inspect_diffs
from diff_splice.models import HunkRelation
from diff_splice.parser import parse_diff_file
from diff_splice.resolver import build_resolver
from tests.helpers import (
    CALIBRATION_PIPELINE,
    FEATURE_PIPELINE,
    OVERLAP_A,
    OVERLAP_B,
    make_parent_diff,
    write_base_project,
)


def _config(repo: Path, base: str) -> EvalConfig:
    return EvalConfig(
        repo=repo,
        base=base,
        test_cmd="python3 test_pipeline.py",
        metric_cmd="python3 metric.py",
        metric_direction="higher",
        guard_cmd="python3 guard.py",
        timeout=30.0,
    )


def test_disjoint_crossover_beats_both_parents(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_base_project(repo)
    left = tmp_path / "feature.diff"
    right = tmp_path / "calibration.diff"
    make_parent_diff(repo, FEATURE_PIPELINE, left)
    make_parent_diff(repo, CALIBRATION_PIPELINE, right)

    graph = inspect_diffs([parse_diff_file(left), parse_diff_file(right)])
    assert graph.pairs
    assert all(
        pair.relation in {HunkRelation.DISJOINT, HunkRelation.ADJACENT, HunkRelation.OVERLAPPING}
        for pair in graph.pairs
    )

    result = crossover_diffs(
        _config(repo, base),
        [parse_diff_file(left), parse_diff_file(right)],
    )
    parent_metrics = [item.metric for item in result.parent_evals]
    assert parent_metrics == [10.0, 5.0]
    assert result.hybrid_eval is not None
    assert result.hybrid_eval.eligible
    assert result.hybrid_eval.metric == 15.0
    assert result.winner_label == "hybrid"
    assert result.winner_metric == 15.0
    assert "return 10" in result.winner_patch
    assert "return 5" in result.winner_patch


def test_overlapping_conflict_detected_and_fail_strategy(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_base_project(repo)
    left = tmp_path / "a.diff"
    right = tmp_path / "b.diff"
    make_parent_diff(repo, OVERLAP_A, left)
    make_parent_diff(repo, OVERLAP_B, right)
    graph = inspect_diffs([parse_diff_file(left), parse_diff_file(right)])
    assert graph.counts()["overlapping"] >= 1

    result = crossover_diffs(
        _config(repo, base),
        [parse_diff_file(left), parse_diff_file(right)],
        resolver=build_resolver("deterministic", strategy="fail"),
    )
    assert result.hybrid_eval is not None
    assert not result.hybrid_eval.eligible
    assert result.hybrid_eval.rejected_reason is not None
    assert result.winner_label == "a.diff"
    assert result.winner_metric == 10.0


class _MockOllama(BaseHTTPRequestHandler):
    merged: str = ""

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        _ = self.rfile.read(length)
        payload = json.dumps({"response": self.merged}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


def test_mock_ollama_resolves_overlapping_conflict(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = write_base_project(repo)
    left = tmp_path / "a.diff"
    right = tmp_path / "b.diff"
    make_parent_diff(repo, OVERLAP_A, left)
    make_parent_diff(repo, OVERLAP_B, right)

    merged = OVERLAP_A  # resolver picks the stronger parent A body
    _MockOllama.merged = merged
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOllama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host_raw = server.server_address[0]
        host = host_raw.decode("ascii") if isinstance(host_raw, bytes) else str(host_raw)
        port = int(server.server_address[1])
        resolver = build_resolver(
            "ollama",
            strategy="fail",
            ollama_url=f"http://{host}:{port}",
            ollama_model="mock",
        )
        result = crossover_diffs(
            _config(repo, base),
            [parse_diff_file(left), parse_diff_file(right)],
            resolver=resolver,
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)

    assert result.hybrid_eval is not None
    assert result.hybrid_eval.eligible
    assert result.hybrid_eval.metric == 10.0
    assert result.splice is not None
    assert any(item["strategy"] == "ollama" for item in result.splice.resolutions)
