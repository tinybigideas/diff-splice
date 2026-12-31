# diff-splice

`diff-splice` is a small, MIT-licensed Python CLI and library for **evolutionary diff crossover** and **hunk-by-hunk ablation** on local AI coding runs.

Overnight RSI loops with 14B–30B coding models often leave a bank of independent near-misses: candidate A finds a useful feature, candidate B finds a calibration tweak, and single-track hill-climbing never tries the combination. Point `diff-splice` at those unified diffs against a common git base and it will classify hunk interactions, splice compatible parents, score the hybrids, and strip dead-weight hunks from the winner.

The tool is deliberately local: evaluation commands run in isolated git worktrees, and optional conflict resolution can call a local Ollama HTTP endpoint (`11434` / `11435`). No cloud API is required.

Evaluation clears candidate `__pycache__` directories and sets `PYTHONDONTWRITEBYTECODE=1` so same-second, same-size edits cannot score stale bytecode.

## Install

```bash
python3 -m pip install -e ".[dev]"
```

Python 3.11+ is required. Runtime dependencies are `git` plus Tree-sitter grammars for JavaScript, TypeScript, and Python (`tree-sitter`, `tree-sitter-javascript`, `tree-sitter-typescript`, `tree-sitter-python`). Those packages installed cleanly as wheels in typical CPython environments and are declared as core dependencies so `--strategy auto` can AST-splice without extras.

The same packages are also available as the optional extra `diff-splice[ast]`. If Tree-sitter is unavailable, Python files still splice through the standard-library `ast` module; JavaScript and TypeScript AST fallback then stays disabled and crossover keeps the historical three-way merge result.

## Commands

### Inspect hunk interactions

```bash
diff-splice inspect candidate-a.diff candidate-b.diff
```

Each cross-candidate hunk pair on a shared file is labelled **disjoint**, **adjacent**, or **overlapping**, with 1-indexed changed-line ranges (context lines are ignored, so independent edits stay composable).

### Crossover

```bash
diff-splice crossover \
  --repo . \
  --base HEAD \
  --test-cmd 'pytest -q' \
  --metric-cmd 'python3 metric.py' \
  --metric-direction higher \
  --guard-cmd 'python3 guard.py' \
  --protect frozen/ \
  parent-a.diff parent-b.diff
```

Parents are applied in memory, then spliced:

- disjoint and adjacent edits combine by deterministic three-way merge;
- overlapping edits go through `--resolver deterministic` (default `--conflict-strategy three-way`) or `--resolver ollama --ollama-url http://127.0.0.1:11434`.

`--strategy` controls how a conflicted single file is handled:

- `auto` (default): try the line-level three-way merge first. If `git merge-file` reports conflicts and the path ends in `.js`, `.mjs`, `.cjs`, `.ts`, `.tsx`, or `.py`, fall back to AST/symbol-level splicing.
- `three-way`: keep the historical behaviour and reject the hybrid when the line-level merge conflicts.
- `ast`: splice supported files by top-level symbol even when three-way merge would have succeeded.

AST-aware splicing parses the base and both parents into top-level symbols: functions, classes, exported `const` / `let` / `var` bindings, imports, CommonJS/ES export lists, and the remaining top-level statements. Unchanged formatting and trivia stay attached to their symbols. When parent A edits symbol X and parent B edits symbol Y, or either parent adds a new helper, both edits are written into the hybrid. When both parents edit the same symbol, `diff-splice` first tries a per-symbol three-way merge; if that still conflicts, it emits a bounded set of symbol-level hybrid combinations (prefer A, prefer B, and the small cartesian product) and keeps the best candidate that passes the test/metric harness. Candidates that fail syntax validation are discarded, so a hybrid never ships with broken JavaScript, TypeScript, or Python.

`--conflict-strategy fail|ours|theirs` remains an explicit override and does not trigger the AST fallback.

Every hybrid is scored in a fresh worktree. `--metric-direction` may be `higher` or `lower`. `--protect` rejects any candidate that touches a frozen path. The JSON report keeps the original fields and adds `strategy` (`three-way` or `ast-splice`), `symbol_notes`, and `hybrid_candidates`.

Example: two parents edit different functions in `confidence.js` and each appends a helper. Line-level merge conflicts at the insertion point; `--strategy auto` still builds a hybrid:

```bash
diff-splice crossover \
  --repo . \
  --base HEAD \
  --strategy auto \
  --test-cmd 'node test_confidence.js' \
  --metric-cmd 'node metric.js' \
  parent-a.diff parent-b.diff
```

### Ablate

```bash
diff-splice ablate \
  --repo . \
  --base HEAD \
  --diff winner.diff \
  --test-cmd 'pytest -q' \
  --metric-cmd 'python3 metric.py' \
  --metric-direction higher \
  --out ablation-out
```

The winning diff is re-diffed at zero context so nearby independent edits become separate ablation units. Leave-one-out evaluation records each unit’s marginal metric contribution. Greedy backward ablation then drops any unit whose removal keeps the tests green and preserves or improves the metric. Outputs: `ablation.md`, `ablation.json`, and `minimal.diff`.

### Evolve a bank

```bash
diff-splice evolve \
  --repo . \
  --base HEAD \
  --diffs-dir small-gains/ \
  --test-cmd 'pytest -q' \
  --metric-cmd 'python3 metric.py' \
  --metric-direction higher \
  --out evolve-out
```

The runner loads `*.diff` / `*.patch` files, scores the parents, pairs them, splices compatible combinations, ablates any hybrid that beats the best parent, and writes `winner.diff` plus a provenance `ledger.json`.

## Library

```python
from pathlib import Path
from diff_splice import inspect_diffs, parse_unified_diff

left = parse_unified_diff(Path("a.diff").read_text(), source="a.diff")
right = parse_unified_diff(Path("b.diff").read_text(), source="b.diff")
print(inspect_diffs([left, right]).render_text())
```

## Demo

```bash
python3 examples/run_demo.py
```

The demo builds a fixture git repository, writes two small-gain diffs (one of them carrying a noisy hunk), recombines them, and checks that ablation keeps the signal and drops the noise.

## Development

```bash
python3 -m ruff check src tests examples
python3 -m mypy --strict
python3 -m pytest
```

## Licence

MIT. See [LICENSE](LICENSE).
