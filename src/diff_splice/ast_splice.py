"""AST/symbol-level splicing for single-file JavaScript, TypeScript, and Python."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from diff_splice.gitops import merge_file_text
from diff_splice.languages import ast_supported
from diff_splice.symbols import Symbol, SymbolFile, SymbolParseError, parse_symbols, syntax_ok

_MAX_COLLISION_SYMBOLS = 3
_EXPORT_LIST = re.compile(
    r"^(?P<prefix>\s*(?:module\.)?exports\s*=\s*\{)(?P<body>.*)(?P<suffix>\}\s*;?\s*)$",
    re.DOTALL,
)
_ES_EXPORT_LIST = re.compile(
    r"^(?P<prefix>\s*export\s*\{)(?P<body>.*)(?P<suffix>\}\s*;?\s*)$",
    re.DOTALL,
)


@dataclass
class AstSpliceResult:
    candidates: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    collisions: list[str] = field(default_factory=list)
    backend: str = ""
    unresolved: str | None = None

    @property
    def ok(self) -> bool:
        return self.unresolved is None and bool(self.candidates)


def ast_splice_file(path: str, base: str, ours: str, theirs: str) -> AstSpliceResult:
    """Splice two parent versions of ``path`` at top-level symbol granularity."""
    if not ast_supported(path):
        return AstSpliceResult(unresolved=f"AST splicing is not supported for {path}")
    try:
        base_file = parse_symbols(path, base)
        ours_file = parse_symbols(path, ours)
        theirs_file = parse_symbols(path, theirs)
    except SymbolParseError as exc:
        return AstSpliceResult(unresolved=str(exc))

    if not syntax_ok(path, base) or not syntax_ok(path, ours) or not syntax_ok(path, theirs):
        return AstSpliceResult(unresolved=f"{path}: parent or base source has syntax errors")

    plan = _plan_splice(base_file, ours_file, theirs_file)
    candidates: list[str] = []
    notes = list(plan.notes)
    for choice in plan.choices:
        rendered = _render_choice(base_file, ours_file, theirs_file, plan, choice)
        if rendered is None:
            continue
        if not syntax_ok(path, rendered):
            notes.append("rejected a candidate that failed syntax validation")
            continue
        if rendered not in candidates:
            candidates.append(rendered)

    if not candidates:
        return AstSpliceResult(
            notes=notes,
            collisions=plan.collisions,
            backend=base_file.backend,
            unresolved=f"{path}: AST splice produced no syntax-valid candidate",
        )
    notes.append(
        f"ast-splice backend={base_file.backend} candidates={len(candidates)} "
        f"collisions={','.join(plan.collisions) if plan.collisions else 'none'}"
    )
    return AstSpliceResult(
        candidates=candidates,
        notes=notes,
        collisions=plan.collisions,
        backend=base_file.backend,
    )


@dataclass
class _SplicePlan:
    order: list[str]
    collisions: list[str]
    notes: list[str]
    choices: list[dict[str, str]]
    merged_bodies: dict[str, str]
    origins: dict[str, str]


def _plan_splice(base: SymbolFile, ours: SymbolFile, theirs: SymbolFile) -> _SplicePlan:
    base_map = base.by_key()
    ours_map = ours.by_key()
    theirs_map = theirs.by_key()
    keys = _merged_key_order(base, ours, theirs)
    collisions: list[str] = []
    notes: list[str] = []
    merged_bodies: dict[str, str] = {}
    origins: dict[str, str] = {}
    pending_collisions: list[str] = []

    for key in keys:
        base_sym = base_map.get(key)
        ours_sym = ours_map.get(key)
        theirs_sym = theirs_map.get(key)
        decision = _decide_symbol(key, base_sym, ours_sym, theirs_sym)
        if decision.kind == "omit":
            origins[key] = "omit"
            notes.append(f"{key}: omitted ({decision.detail})")
            continue
        if decision.kind == "take":
            origins[key] = decision.origin
            notes.append(f"{key}: took {decision.origin} ({decision.detail})")
            continue
        if decision.kind == "merged":
            origins[key] = "merged"
            merged_bodies[key] = decision.body or ""
            notes.append(f"{key}: {decision.detail}")
            continue
        pending_collisions.append(key)
        collisions.append(key)
        notes.append(f"{key}: collision ({decision.detail})")

    choices = _collision_choices(pending_collisions, ours_map, theirs_map, base_map)
    return _SplicePlan(
        order=keys,
        collisions=collisions,
        notes=notes,
        choices=choices,
        merged_bodies=merged_bodies,
        origins=origins,
    )


@dataclass(frozen=True)
class _Decision:
    kind: str
    origin: str = "base"
    detail: str = ""
    body: str | None = None


def _decide_symbol(
    key: str,
    base_sym: Symbol | None,
    ours_sym: Symbol | None,
    theirs_sym: Symbol | None,
) -> _Decision:
    ours_text = None if ours_sym is None else ours_sym.text
    theirs_text = None if theirs_sym is None else theirs_sym.text
    base_text = None if base_sym is None else base_sym.text

    if ours_sym is None and theirs_sym is None:
        return _Decision(kind="omit", detail="deleted by both parents")
    if ours_text == theirs_text:
        if ours_sym is None:
            return _Decision(kind="omit", detail="deleted by both parents")
        origin = "both" if ours_text != base_text else "base"
        return _Decision(kind="take", origin=origin, detail="parents agree")
    if ours_text == base_text:
        if theirs_sym is None:
            return _Decision(kind="omit", detail="deleted by theirs")
        return _Decision(kind="take", origin="theirs", detail="only theirs changed this symbol")
    if theirs_text == base_text:
        if ours_sym is None:
            return _Decision(kind="omit", detail="deleted by ours")
        return _Decision(kind="take", origin="ours", detail="only ours changed this symbol")

    # Both parents changed the symbol, possibly from a missing base (both added).
    if (
        base_sym is not None
        and ours_sym is not None
        and theirs_sym is not None
        and ours_sym.body != theirs_sym.body
    ):
        merged, conflicts = merge_file_text(base_sym.body, ours_sym.body, theirs_sym.body)
        if conflicts == 0 and merged != "":
            leading = _pick_leading(base_sym, ours_sym, theirs_sym)
            return _Decision(
                kind="merged",
                origin="merged",
                detail="clean per-symbol three-way merge",
                body=f"{leading}{merged}",
            )
        union = _try_export_union(key, ours_sym, theirs_sym)
        if union is not None:
            return _Decision(
                kind="merged",
                origin="merged",
                detail="unioned export list",
                body=union,
            )
    elif ours_sym is not None and theirs_sym is not None:
        union = _try_export_union(key, ours_sym, theirs_sym)
        if union is not None:
            return _Decision(
                kind="merged",
                origin="merged",
                detail="unioned export list",
                body=union,
            )
    return _Decision(kind="collision", detail="both parents changed this symbol differently")


def _pick_leading(base_sym: Symbol, ours_sym: Symbol, theirs_sym: Symbol) -> str:
    if ours_sym.leading == theirs_sym.leading:
        return ours_sym.leading
    if ours_sym.leading == base_sym.leading:
        return theirs_sym.leading
    if theirs_sym.leading == base_sym.leading:
        return ours_sym.leading
    return ours_sym.leading


def _try_export_union(key: str, ours_sym: Symbol, theirs_sym: Symbol) -> str | None:
    if not key.startswith("export:"):
        return None
    ours_names = _export_names(ours_sym.body)
    theirs_names = _export_names(theirs_sym.body)
    if ours_names is None or theirs_names is None:
        return None
    merged_names = list(dict.fromkeys([*ours_names, *theirs_names]))
    rebuilt = _rebuild_export(ours_sym.body, merged_names)
    if rebuilt is None:
        rebuilt = _rebuild_export(theirs_sym.body, merged_names)
    if rebuilt is None:
        return None
    leading = ours_sym.leading
    return f"{leading}{rebuilt}"


def _export_names(body: str) -> list[str] | None:
    match = _EXPORT_LIST.match(body) or _ES_EXPORT_LIST.match(body)
    if match is None:
        return None
    names: list[str] = []
    for raw in match.group("body").split(","):
        item = raw.strip()
        if not item:
            continue
        # Keep simple identifier / alias forms only.
        token = item.split(" as ", 1)[0].strip()
        if not re.fullmatch(r"[A-Za-z_$][\w$]*", token):
            return None
        names.append(item)
    return names


def _rebuild_export(template: str, names: list[str]) -> str | None:
    match = _EXPORT_LIST.match(template) or _ES_EXPORT_LIST.match(template)
    if match is None:
        return None
    inner = ", ".join(names)
    original_inner = match.group("body")
    if "\n" in original_inner:
        rendered_inner = "\n  " + ",\n  ".join(names) + "\n"
    else:
        pad = " " if original_inner.startswith(" ") or original_inner == "" else ""
        rendered_inner = f"{pad}{inner}{' ' if original_inner.endswith(' ') else ''}"
    return f"{match.group('prefix')}{rendered_inner}{match.group('suffix')}"


def _collision_choices(
    collisions: list[str],
    ours_map: dict[str, Symbol],
    theirs_map: dict[str, Symbol],
    base_map: dict[str, Symbol],
) -> list[dict[str, str]]:
    if not collisions:
        return [{}]
    bounded = collisions[:_MAX_COLLISION_SYMBOLS]
    extras = collisions[_MAX_COLLISION_SYMBOLS:]
    choices: list[dict[str, str]] = []
    # Always include the two one-sided resolutions so runtime stays bounded.
    choices.append({key: "ours" for key in collisions})
    choices.append({key: "theirs" for key in collisions})
    if extras:
        return _unique_choices(choices)
    total = 1 << len(bounded)
    for mask in range(total):
        choice: dict[str, str] = {}
        for index, key in enumerate(bounded):
            choice[key] = "ours" if (mask & (1 << index)) == 0 else "theirs"
        # Prefer a parent that still has the symbol; fall back to the other.
        for key, origin in list(choice.items()):
            table = ours_map if origin == "ours" else theirs_map
            other = theirs_map if origin == "ours" else ours_map
            if key not in table and key in other:
                choice[key] = "theirs" if origin == "ours" else "ours"
            elif key not in table and key not in other and key in base_map:
                choice[key] = "omit"
        choices.append(choice)
    return _unique_choices(choices)


def _unique_choices(choices: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[tuple[tuple[str, str], ...]] = set()
    unique: list[dict[str, str]] = []
    for choice in choices:
        frozen = tuple(sorted(choice.items()))
        if frozen in seen:
            continue
        seen.add(frozen)
        unique.append(choice)
    return unique


def _merged_key_order(base: SymbolFile, ours: SymbolFile, theirs: SymbolFile) -> list[str]:
    order: list[str] = []
    seen: set[str] = set()

    def append_from(symbols: tuple[Symbol, ...]) -> None:
        for symbol in symbols:
            if symbol.key not in seen:
                # Insert after the nearest preceding key that is already placed.
                order.append(symbol.key)
                seen.add(symbol.key)

    for symbol in base.symbols:
        order.append(symbol.key)
        seen.add(symbol.key)

    _insert_additions(order, seen, base, ours)
    _insert_additions(order, seen, base, theirs)
    # Keep any remaining keys in parent order for stability.
    append_from(ours.symbols)
    append_from(theirs.symbols)
    return order


def _insert_additions(
    order: list[str],
    seen: set[str],
    base: SymbolFile,
    parent: SymbolFile,
) -> None:
    base_keys = {symbol.key for symbol in base.symbols}
    previous: str | None = None
    for symbol in parent.symbols:
        if symbol.key in base_keys or symbol.key in seen:
            previous = symbol.key if symbol.key in seen else previous
            continue
        insert_at = len(order)
        if previous is not None and previous in order:
            insert_at = order.index(previous) + 1
            while insert_at < len(order) and order[insert_at] not in base_keys:
                insert_at += 1
        order.insert(insert_at, symbol.key)
        seen.add(symbol.key)
        previous = symbol.key


def _render_choice(
    base: SymbolFile,
    ours: SymbolFile,
    theirs: SymbolFile,
    plan: _SplicePlan,
    choice: dict[str, str],
) -> str | None:
    base_map = base.by_key()
    ours_map = ours.by_key()
    theirs_map = theirs.by_key()
    parts: list[str] = []
    for key in plan.order:
        origin = plan.origins.get(key)
        if key in choice:
            origin = choice[key]
        if origin == "omit":
            continue
        if origin == "merged":
            body = plan.merged_bodies.get(key)
            if body is None:
                return None
            parts.append(body)
            continue
        symbol = _symbol_for_origin(origin or "base", key, base_map, ours_map, theirs_map)
        if symbol is None:
            continue
        parts.append(symbol.text)
    trailer = _pick_trailer(base, ours, theirs)
    return "".join(parts) + trailer


def _symbol_for_origin(
    origin: str,
    key: str,
    base_map: dict[str, Symbol],
    ours_map: dict[str, Symbol],
    theirs_map: dict[str, Symbol],
) -> Symbol | None:
    if origin == "ours":
        return ours_map.get(key) or theirs_map.get(key) or base_map.get(key)
    if origin == "theirs":
        return theirs_map.get(key) or ours_map.get(key) or base_map.get(key)
    if origin == "both":
        return ours_map.get(key) or theirs_map.get(key) or base_map.get(key)
    return base_map.get(key) or ours_map.get(key) or theirs_map.get(key)


def _pick_trailer(base: SymbolFile, ours: SymbolFile, theirs: SymbolFile) -> str:
    if ours.trailer == theirs.trailer:
        return ours.trailer
    if ours.trailer == base.trailer:
        return theirs.trailer
    if theirs.trailer == base.trailer:
        return ours.trailer
    return ours.trailer
