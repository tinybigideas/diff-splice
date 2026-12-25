"""Single-file JavaScript fixture used by AST crossover regression tests."""

from __future__ import annotations

from pathlib import Path

from tests.conftest import commit_all, init_repo, write_diff_against_head

BASE_CONFIDENCE = """\
const EPS = 1e-9;

function clamp(x, lo, hi) {
  if (x < lo) return lo;
  if (x > hi) return hi;
  return x;
}

function confidence(raw) {
  const scaled = raw * 1.0;
  const shifted = scaled + 0.0;
  return clamp(shifted, 0, 1);
}

function calibrate(raw) {
  const scaled = raw * 1.0;
  const shifted = scaled + 0.0;
  return clamp(shifted, 0, 1);
}

module.exports = { confidence, calibrate, clamp };
"""

PARENT_A_CONFIDENCE = """\
const EPS = 1e-9;

function clamp(x, lo, hi) {
  if (x < lo) return lo;
  if (x > hi) return hi;
  return x;
}

function confidence(raw) {
  const scaled = raw * 1.25;
  const shifted = scaled + 0.05;
  return clamp(shifted, 0, 1);
}

function calibrate(raw) {
  const scaled = raw * 1.0;
  const shifted = scaled + 0.0;
  return clamp(shifted, 0, 1);
}

module.exports = { confidence, calibrate, clamp };

function lift(raw) {
  return raw + 0.1;
}
"""

PARENT_B_CONFIDENCE = """\
const EPS = 1e-9;

function clamp(x, lo, hi) {
  if (x < lo) return lo;
  if (x > hi) return hi;
  return x;
}

function confidence(raw) {
  const scaled = raw * 1.0;
  const shifted = scaled + 0.0;
  return clamp(shifted, 0, 1);
}

function calibrate(raw) {
  const scaled = raw * 1.1;
  const shifted = scaled + 0.04;
  return clamp(shifted, 0, 1);
}

module.exports = { confidence, calibrate, clamp };

function dampen(raw) {
  return raw - 0.1;
}
"""

PARENT_A_SAME_SYMBOL = """\
const EPS = 1e-9;

function clamp(x, lo, hi) {
  if (x < lo) return lo;
  if (x > hi) return hi;
  return x;
}

function confidence(raw) {
  const scaled = raw * 1.4;
  const shifted = scaled + 0.08;
  return clamp(shifted, 0, 1);
}

function calibrate(raw) {
  const scaled = raw * 1.0;
  const shifted = scaled + 0.0;
  return clamp(shifted, 0, 1);
}

module.exports = { confidence, calibrate, clamp };
"""

PARENT_B_SAME_SYMBOL = """\
const EPS = 1e-9;

function clamp(x, lo, hi) {
  if (x < lo) return lo;
  if (x > hi) return hi;
  return x;
}

function confidence(raw) {
  const scaled = raw * 0.5;
  const shifted = scaled + 0.0;
  return clamp(shifted, 0, 1);
}

function calibrate(raw) {
  const scaled = raw * 1.1;
  const shifted = scaled + 0.04;
  return clamp(shifted, 0, 1);
}

module.exports = { confidence, calibrate, clamp };
"""

TEST_JS = """\
const { confidence, calibrate } = require("./confidence");

function assert(cond, message) {
  if (!cond) {
    throw new Error(message);
  }
}

const c = confidence(0.4);
const k = calibrate(0.4);
assert(c >= 0 && c <= 1, "confidence out of range");
assert(k >= 0 && k <= 1, "calibrate out of range");
assert(Number.isFinite(c) && Number.isFinite(k), "non-finite score");
"""

METRIC_JS = """\
const { confidence, calibrate } = require("./confidence");
const score = confidence(0.4) + calibrate(0.4);
console.log(score);
"""


def write_js_project(repo: Path) -> str:
    init_repo(repo)
    (repo / "confidence.js").write_text(BASE_CONFIDENCE, encoding="utf-8")
    (repo / "test_confidence.js").write_text(TEST_JS, encoding="utf-8")
    (repo / "metric.js").write_text(METRIC_JS, encoding="utf-8")
    return commit_all(repo, "base")


def make_js_parent_diff(repo: Path, content: str, dest: Path) -> str:
    (repo / "confidence.js").write_text(content, encoding="utf-8")
    return write_diff_against_head(repo, dest)
