"""Evolutionary diff crossover and hunk-by-hunk ablation."""

from diff_splice.ablate import AblationReport, ablate_diff
from diff_splice.crossover import CrossoverResult, crossover_diffs
from diff_splice.evolve import EvolveResult, evolve_bank
from diff_splice.hunk_graph import HunkGraph, inspect_diffs
from diff_splice.models import FileDiff, Hunk, UnifiedDiff
from diff_splice.parser import parse_unified_diff

__all__ = [
    "AblationReport",
    "CrossoverResult",
    "EvolveResult",
    "FileDiff",
    "Hunk",
    "HunkGraph",
    "UnifiedDiff",
    "ablate_diff",
    "crossover_diffs",
    "evolve_bank",
    "inspect_diffs",
    "parse_unified_diff",
]

__version__ = "0.1.0"
