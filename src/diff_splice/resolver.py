"""Conflict resolvers for overlapping hunks: deterministic fallback and Ollama."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Literal, Protocol

from diff_splice.gitops import merge_file_text

ConflictStrategy = Literal["three-way", "ours", "theirs", "fail"]
ResolverKind = Literal["deterministic", "ollama"]


@dataclass(frozen=True)
class FileConflict:
    path: str
    base: str
    ours: str
    theirs: str
    ours_label: str
    theirs_label: str


@dataclass(frozen=True)
class Resolution:
    text: str | None
    strategy: str
    unresolved: bool
    detail: str
    alternatives: tuple[str, ...] = ()
    symbol_notes: tuple[str, ...] = ()


class ConflictResolver(Protocol):
    def resolve(self, conflict: FileConflict) -> Resolution:
        """Return merged file text, or unresolved if the conflict cannot be settled."""


@dataclass
class DeterministicResolver:
    strategy: ConflictStrategy = "three-way"

    def resolve(self, conflict: FileConflict) -> Resolution:
        if conflict.ours == conflict.theirs:
            return Resolution(
                text=conflict.ours,
                strategy="identical",
                unresolved=False,
                detail="parents produced identical content",
            )
        if conflict.ours == conflict.base:
            return Resolution(
                text=conflict.theirs,
                strategy="take-theirs",
                unresolved=False,
                detail="only the second parent changed this file",
            )
        if conflict.theirs == conflict.base:
            return Resolution(
                text=conflict.ours,
                strategy="take-ours",
                unresolved=False,
                detail="only the first parent changed this file",
            )
        if self.strategy == "ours":
            return Resolution(
                text=conflict.ours,
                strategy="ours",
                unresolved=False,
                detail=f"kept {conflict.ours_label}",
            )
        if self.strategy == "theirs":
            return Resolution(
                text=conflict.theirs,
                strategy="theirs",
                unresolved=False,
                detail=f"kept {conflict.theirs_label}",
            )
        if self.strategy == "fail":
            return Resolution(
                text=None,
                strategy="fail",
                unresolved=True,
                detail="overlapping edits rejected by fail strategy",
            )
        merged, conflicts = merge_file_text(conflict.base, conflict.ours, conflict.theirs)
        if conflicts == 0:
            return Resolution(
                text=merged,
                strategy="three-way",
                unresolved=False,
                detail="clean three-way merge",
            )
        return Resolution(
            text=None,
            strategy="three-way",
            unresolved=True,
            detail=f"three-way merge left {conflicts} conflict(s)",
        )


@dataclass
class OllamaResolver:
    url: str = "http://127.0.0.1:11434"
    model: str = "llama3.2"
    timeout: float = 60.0
    fallback: DeterministicResolver | None = None

    def resolve(self, conflict: FileConflict) -> Resolution:
        deterministic = DeterministicResolver(strategy="three-way").resolve(conflict)
        if not deterministic.unresolved:
            return deterministic
        prompt = _build_prompt(conflict)
        try:
            text = _ollama_generate(self.url, self.model, prompt, self.timeout)
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            KeyError,
            OSError,
        ) as exc:
            if self.fallback is not None:
                fallback = self.fallback.resolve(conflict)
                return Resolution(
                    text=fallback.text,
                    strategy=f"ollama-fallback:{fallback.strategy}",
                    unresolved=fallback.unresolved,
                    detail=f"Ollama unavailable ({exc}); {fallback.detail}",
                )
            return Resolution(
                text=None,
                strategy="ollama",
                unresolved=True,
                detail=f"Ollama request failed: {exc}",
            )
        cleaned = _strip_fences(text).strip("\n")
        if cleaned == "":
            return Resolution(
                text=None,
                strategy="ollama",
                unresolved=True,
                detail="Ollama returned empty content",
            )
        needs_newline = (
            conflict.ours.endswith("\n")
            or conflict.theirs.endswith("\n")
            or conflict.base.endswith("\n")
        )
        if cleaned and not cleaned.endswith("\n") and needs_newline:
            cleaned += "\n"
        return Resolution(
            text=cleaned,
            strategy="ollama",
            unresolved=False,
            detail=f"resolved by Ollama model {self.model}",
        )


def build_resolver(
    kind: ResolverKind,
    *,
    strategy: ConflictStrategy = "three-way",
    ollama_url: str = "http://127.0.0.1:11434",
    ollama_model: str = "llama3.2",
    ollama_timeout: float = 60.0,
) -> ConflictResolver:
    fallback = DeterministicResolver(strategy=strategy if strategy != "three-way" else "ours")
    if kind == "ollama":
        return OllamaResolver(
            url=ollama_url.rstrip("/"),
            model=ollama_model,
            timeout=ollama_timeout,
            fallback=fallback,
        )
    return DeterministicResolver(strategy=strategy)


def _build_prompt(conflict: FileConflict) -> str:
    return (
        "You are resolving a merge conflict in a source file from two parent patches.\n"
        "Return ONLY the full merged file contents. Do not add markdown fences or commentary.\n"
        f"Path: {conflict.path}\n"
        f"Parent A ({conflict.ours_label}):\n"
        "----- BASE -----\n"
        f"{conflict.base}"
        "----- PARENT A -----\n"
        f"{conflict.ours}"
        "----- PARENT B -----\n"
        f"{conflict.theirs}"
        "----- END -----\n"
    )


def _ollama_generate(url: str, model: str, prompt: str, timeout: float) -> str:
    endpoint = f"{url}/api/generate"
    payload = json.dumps({"model": model, "prompt": prompt, "stream": False}).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read().decode("utf-8"))
    if "response" in body:
        return str(body["response"])
    message = body.get("message")
    if isinstance(message, dict) and "content" in message:
        return str(message["content"])
    raise KeyError("Ollama response missing 'response'")


def _strip_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines) + ("\n" if text.endswith("\n") else "")
    return text
