"""Command-line interface for diff-splice."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from diff_splice.ablate import ablate_diff
from diff_splice.crossover import crossover_diffs, load_diffs
from diff_splice.evaluate import EvalConfig
from diff_splice.evolve import evolve_bank, load_diff_dir
from diff_splice.gitops import GitError, resolve_commit, resolve_repo
from diff_splice.hunk_graph import inspect_diffs
from diff_splice.parser import DiffParseError, parse_diff_file
from diff_splice.protect import ProtectedPathError, normalise_protect
from diff_splice.report import write_json, write_text
from diff_splice.resolver import ConflictResolver, ConflictStrategy, ResolverKind, build_resolver


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (DiffParseError, GitError, ProtectedPathError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="diff-splice",
        description=(
            "Evolutionary diff crossover and hunk-by-hunk ablation for local coding runs."
        ),
    )
    parser.add_argument("--version", action="version", version="diff-splice 0.2.0")
    sub = parser.add_subparsers(dest="command", required=True)

    inspect = sub.add_parser("inspect", help="Parse diffs and classify hunk pairs")
    inspect.add_argument("diffs", nargs="+", type=Path, help="Unified diff files")
    inspect.add_argument("--json", action="store_true", help="Emit JSON")
    inspect.set_defaults(func=_cmd_inspect)

    crossover = sub.add_parser("crossover", help="Splice parent diffs and evaluate hybrids")
    _add_eval_flags(crossover)
    crossover.add_argument("diffs", nargs="+", type=Path, help="Parent unified diffs")
    crossover.add_argument("--out", type=Path, default=Path("diff-splice-out"))
    crossover.add_argument("--json", action="store_true")
    crossover.set_defaults(func=_cmd_crossover)

    ablate = sub.add_parser("ablate", help="Leave-one-out / greedy hunk ablation")
    _add_eval_flags(ablate)
    ablate.add_argument("--diff", type=Path, required=True, help="Winning multi-hunk diff")
    ablate.add_argument("--out", type=Path, default=Path("diff-splice-out"))
    ablate.add_argument("--json", action="store_true")
    ablate.set_defaults(func=_cmd_ablate)

    evolve = sub.add_parser("evolve", help="Pair, splice, and ablate a directory of diffs")
    _add_eval_flags(evolve)
    evolve.add_argument("--diffs-dir", type=Path, required=True)
    evolve.add_argument("--out", type=Path, default=Path("diff-splice-out"))
    evolve.add_argument("--no-ablate", action="store_true")
    evolve.add_argument("--json", action="store_true")
    evolve.set_defaults(func=_cmd_evolve)
    return parser


def _add_eval_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", type=Path, default=Path(), help="Git repository")
    parser.add_argument("--base", default="HEAD", help="Common base commit")
    parser.add_argument("--test-cmd", required=True, help="Command that must exit 0")
    parser.add_argument("--metric-cmd", required=True, help="Command that prints a metric")
    parser.add_argument(
        "--metric-direction",
        choices=("lower", "higher"),
        default="higher",
    )
    parser.add_argument("--guard-cmd", default=None)
    parser.add_argument("--protect", action="append", default=[], help="Frozen path")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--metric-key", default=None)
    parser.add_argument(
        "--resolver",
        choices=("deterministic", "ollama"),
        default="deterministic",
    )
    parser.add_argument(
        "--conflict-strategy",
        choices=("three-way", "ours", "theirs", "fail"),
        default="three-way",
    )
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--ollama-model", default="llama3.2")
    parser.add_argument("--ollama-timeout", type=float, default=60.0)
    parser.add_argument(
        "--strategy",
        choices=("auto", "three-way", "ast"),
        default="auto",
        help=(
            "Hybrid splice strategy: auto tries three-way merge and falls back to "
            "AST-aware splicing on conflict for JS/TS/Python files"
        ),
    )


def _eval_config(args: argparse.Namespace) -> EvalConfig:
    repo = resolve_repo(args.repo)
    base = resolve_commit(repo, args.base)
    return EvalConfig(
        repo=repo,
        base=base,
        test_cmd=args.test_cmd,
        metric_cmd=args.metric_cmd,
        metric_direction=args.metric_direction,
        guard_cmd=args.guard_cmd,
        protect=normalise_protect(args.protect),
        timeout=args.timeout,
        metric_key=args.metric_key,
    )


def _resolver(args: argparse.Namespace) -> ConflictResolver:
    kind: ResolverKind = args.resolver
    strategy: ConflictStrategy = args.conflict_strategy
    return build_resolver(
        kind,
        strategy=strategy,
        ollama_url=args.ollama_url,
        ollama_model=args.ollama_model,
        ollama_timeout=args.ollama_timeout,
    )


def _cmd_inspect(args: argparse.Namespace) -> int:
    diffs = [parse_diff_file(path) for path in args.diffs]
    graph = inspect_diffs(diffs)
    if args.json:
        print(json.dumps(graph.as_dict(), indent=2, sort_keys=True))
    else:
        print(graph.render_text(), end="")
    return 0


def _cmd_crossover(args: argparse.Namespace) -> int:
    config = _eval_config(args)
    parents = load_diffs(args.diffs)
    result = crossover_diffs(config, parents, resolver=_resolver(args), strategy=args.strategy)
    args.out.mkdir(parents=True, exist_ok=True)
    write_json(args.out / "crossover.json", result.as_dict())
    if result.winner_patch:
        write_text(args.out / "winner.diff", result.winner_patch)
    if args.json:
        print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    else:
        print(f"Winner: {result.winner_label} metric={result.winner_metric}")
        if result.hybrid_eval is not None:
            print(
                "Hybrid: "
                f"eligible={result.hybrid_eval.eligible} metric={result.hybrid_eval.metric} "
                f"reason={result.hybrid_eval.rejected_reason}"
            )
        for parent in result.parent_evals:
            print(f"Parent {parent.label}: eligible={parent.eligible} metric={parent.metric}")
        print(f"Wrote {args.out}")
    return 0 if result.winner_metric is not None else 1


def _cmd_ablate(args: argparse.Namespace) -> int:
    config = _eval_config(args)
    diff = parse_diff_file(args.diff)
    report = ablate_diff(config, diff)
    args.out.mkdir(parents=True, exist_ok=True)
    write_json(args.out / "ablation.json", report.as_dict())
    write_text(args.out / "ablation.md", report.render_markdown())
    write_text(args.out / "minimal.diff", report.minimal_patch)
    if args.json:
        print(json.dumps(report.as_dict(), indent=2, sort_keys=True))
    else:
        print(report.render_markdown(), end="")
        print(f"Minimal metric: {report.minimal_eval.metric}")
        print(f"Wrote {args.out}")
    return 0 if report.minimal_eval.eligible else 1


def _cmd_evolve(args: argparse.Namespace) -> int:
    config = _eval_config(args)
    diffs = load_diff_dir(args.diffs_dir)
    result = evolve_bank(
        config,
        diffs,
        resolver=_resolver(args),
        ablate_winners=not args.no_ablate,
        strategy=args.strategy,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    write_json(args.out / "ledger.json", result.ledger)
    write_json(args.out / "evolve.json", result.as_dict())
    if result.winner_patch:
        write_text(args.out / "winner.diff", result.winner_patch)
    if result.ablation is not None:
        write_json(args.out / "ablation.json", result.ablation.as_dict())
        write_text(args.out / "ablation.md", result.ablation.render_markdown())
        write_text(args.out / "minimal.diff", result.ablation.minimal_patch)
    if args.json:
        print(json.dumps(result.as_dict(), indent=2, sort_keys=True))
    else:
        print(f"Winner: {result.winner_label} metric={result.winner_metric}")
        for pair in result.pairs:
            print(
                f"Pair {pair.left} + {pair.right}: hybrid_metric={pair.hybrid_metric} "
                f"winner={pair.winner_label}"
            )
        print(f"Wrote {args.out}")
    return 0 if result.winner_metric is not None else 1
