"""Top-level symbol extraction for JavaScript, TypeScript, and Python."""

from __future__ import annotations

import ast
import hashlib
from dataclasses import dataclass
from typing import Any

from diff_splice.languages import AstLanguage, language_for_path

try:
    from tree_sitter import Language, Parser
except ImportError:  # pragma: no cover - optional at runtime if extras missing
    Language = None  # type: ignore[misc, assignment]
    Parser = None  # type: ignore[misc, assignment]


class SymbolParseError(ValueError):
    """Raised when a source file cannot be parsed into top-level symbols."""


@dataclass(frozen=True)
class Symbol:
    """A top-level declaration or statement, plus the trivia that precedes it."""

    key: str
    kind: str
    name: str | None
    body: str
    leading: str

    @property
    def text(self) -> str:
        return f"{self.leading}{self.body}"


@dataclass(frozen=True)
class SymbolFile:
    language: AstLanguage
    source: str
    symbols: tuple[Symbol, ...]
    trailer: str
    backend: str

    def render(self) -> str:
        return "".join(symbol.text for symbol in self.symbols) + self.trailer

    def by_key(self) -> dict[str, Symbol]:
        return {symbol.key: symbol for symbol in self.symbols}


def parse_symbols(path: str, source: str) -> SymbolFile:
    language = language_for_path(path)
    if language is None:
        raise SymbolParseError(f"AST splicing is not supported for {path}")
    if language == "python":
        parsed = _parse_python_treesitter(source)
        if parsed is not None:
            return parsed
        return _parse_python_stdlib(source)
    parsed_js = _parse_treesitter(language, source)
    if parsed_js is None:
        raise SymbolParseError(
            f"tree-sitter is required to AST-splice {path}; "
            "install tree-sitter, tree-sitter-javascript, and tree-sitter-typescript"
        )
    return parsed_js


def syntax_ok(path: str, source: str) -> bool:
    """Return True when ``source`` parses as valid syntax for ``path``."""
    language = language_for_path(path)
    if language is None:
        return True
    if language == "python":
        if not _python_stdlib_ok(source):
            return False
        if not tree_sitter_available("python"):
            return True
        try:
            return _parse_python_treesitter(source) is not None
        except SymbolParseError:
            return False
    if not tree_sitter_available(language):
        return False
    try:
        return _parse_treesitter(language, source) is not None
    except SymbolParseError:
        return False


def tree_sitter_available(language: AstLanguage) -> bool:
    return _load_language(language) is not None


def _python_stdlib_ok(source: str) -> bool:
    try:
        ast.parse(source)
    except SyntaxError:
        return False
    return True


def _parse_python_treesitter(source: str) -> SymbolFile | None:
    return _parse_treesitter("python", source)


def _parse_treesitter(language: AstLanguage, source: str) -> SymbolFile | None:
    loaded = _load_language(language)
    if loaded is None or Parser is None:
        return None
    parser = Parser(loaded)
    encoded = source.encode("utf-8")
    tree = parser.parse(encoded)
    root = tree.root_node
    if root.has_error:
        raise SymbolParseError(f"{language} source has syntax errors")
    chunks = _treesitter_chunks(encoded, root)
    symbols = _assign_keys(language, chunks)
    trailer = ""
    if chunks:
        last_end = chunks[-1][3]
        trailer = encoded[last_end:].decode("utf-8")
    elif source:
        trailer = source
    rendered = "".join(symbol.text for symbol in symbols) + trailer
    if rendered != source:
        raise SymbolParseError("symbol extraction did not reconstruct the original source")
    return SymbolFile(
        language=language,
        source=source,
        symbols=tuple(symbols),
        trailer=trailer,
        backend="tree-sitter",
    )


def _load_language(language: AstLanguage) -> Any | None:
    if Language is None:
        return None
    try:
        if language == "javascript":
            import tree_sitter_javascript as tsjs

            return Language(tsjs.language())
        if language == "python":
            import tree_sitter_python as tspy

            return Language(tspy.language())
        import tree_sitter_typescript as tsts

        if language == "tsx":
            return Language(tsts.language_tsx())
        return Language(tsts.language_typescript())
    except (ImportError, AttributeError, TypeError, ValueError):
        return None


def _treesitter_chunks(encoded: bytes, root: Any) -> list[tuple[str, str, int, int, Any]]:
    """Return (leading, body, start_byte, end_byte_with_trailer, node) for each symbol.

    Comments and whitespace that sit between top-level nodes are treated as the
    leading trivia of the following symbol so reconstruction preserves formatting.
    """
    named: list[Any] = [
        child
        for child in root.children
        if child.is_named and not child.is_extra and child.type != "comment"
    ]
    chunks: list[tuple[str, str, int, int, Any]] = []
    cursor = 0
    for node in named:
        start = int(node.start_byte)
        body_end = int(node.end_byte)
        leading = encoded[cursor:start].decode("utf-8")
        body = encoded[start:body_end].decode("utf-8")
        chunks.append((leading, body, start, body_end, node))
        cursor = body_end
    return chunks


def _assign_keys(
    language: AstLanguage, chunks: list[tuple[str, str, int, int, Any]]
) -> list[Symbol]:
    symbols: list[Symbol] = []
    seen: dict[str, int] = {}
    other_index = 0
    for leading, body, _start, _end, node in chunks:
        kind, name, base_key = _classify_node(language, node, body)
        if base_key.startswith("other:"):
            base_key = f"other:{other_index}"
            other_index += 1
        count = seen.get(base_key, 0)
        seen[base_key] = count + 1
        key = base_key if count == 0 else f"{base_key}#{count}"
        symbols.append(Symbol(key=key, kind=kind, name=name, body=body, leading=leading))
    return symbols


def _classify_node(language: AstLanguage, node: Any, body: str) -> tuple[str, str | None, str]:
    node_type = str(node.type)
    if language == "python":
        return _classify_python_ts(node, node_type, body)
    return _classify_js_ts(node, node_type, body)


def _classify_python_ts(node: Any, node_type: str, body: str) -> tuple[str, str | None, str]:
    if node_type in {"function_definition", "async_function_definition"}:
        name = _child_text(node, "identifier") or _first_identifier(node)
        return "function", name, f"function:{name or _short_hash(body)}"
    if node_type == "class_definition":
        name = _child_text(node, "identifier") or _first_identifier(node)
        return "class", name, f"class:{name or _short_hash(body)}"
    if node_type == "decorated_definition":
        inner = next(
            (
                child
                for child in node.named_children
                if child.type
                in {
                    "function_definition",
                    "async_function_definition",
                    "class_definition",
                }
            ),
            None,
        )
        if inner is not None:
            return _classify_python_ts(inner, str(inner.type), body)
    if node_type in {"import_statement", "import_from_statement", "future_import_statement"}:
        key = _python_import_key(body)
        return "import", key, f"import:{key}"
    if node_type == "expression_statement":
        assigned = _python_assignment_name(node)
        if assigned:
            return "binding", assigned, f"binding:{assigned}"
    if node_type == "type_alias_statement":
        alias = _first_identifier(node)
        return "binding", alias, f"binding:{alias or _short_hash(body)}"
    return "statement", None, f"other:{_short_hash(body)}"


def _classify_js_ts(node: Any, node_type: str, body: str) -> tuple[str, str | None, str]:
    target = node
    target_type = node_type
    if node_type == "export_statement":
        inner = _export_inner(node)
        if inner is not None:
            target = inner
            target_type = str(inner.type)
        elif _is_default_export(node):
            name = _js_declaration_name(node) or "default"
            return "export", name, f"export:default:{name}"
        else:
            return "export", "named", "export:named"
    if target_type in {
        "function_declaration",
        "generator_function_declaration",
        "function_signature",
    }:
        func_name = _js_declaration_name(target)
        return "function", func_name, f"function:{func_name or _short_hash(body)}"
    if target_type in {"class_declaration", "abstract_class_declaration", "class"}:
        class_name = _js_declaration_name(target)
        return "class", class_name, f"class:{class_name or _short_hash(body)}"
    if target_type in {
        "lexical_declaration",
        "variable_declaration",
        "variable_statement",
    }:
        names = _js_binding_names(target)
        joined = ",".join(names) if names else _short_hash(body)
        return "binding", joined, f"binding:{joined}"
    if target_type in {"import_statement", "import_alias", "import_require_clause"}:
        key = _js_import_key(body)
        return "import", key, f"import:{key}"
    if node_type == "import_statement":
        key = _js_import_key(body)
        return "import", key, f"import:{key}"
    if node_type == "expression_statement":
        export_name = _commonjs_export_name(node, body)
        if export_name:
            return "export", export_name, f"export:{export_name}"
        assigned = _js_assignment_name(node)
        if assigned:
            return "binding", assigned, f"binding:{assigned}"
    if node_type in {"interface_declaration", "type_alias_declaration", "enum_declaration"}:
        decl_name = _js_declaration_name(node)
        kind = node_type.split("_", 1)[0]
        return kind, decl_name, f"{kind}:{decl_name or _short_hash(body)}"
    if node_type == "export_statement":
        return "export", "named", "export:named"
    return "statement", None, f"other:{_short_hash(body)}"


def _export_inner(node: Any) -> Any | None:
    for child in node.named_children:
        if child.type in {
            "function_declaration",
            "generator_function_declaration",
            "class_declaration",
            "abstract_class_declaration",
            "lexical_declaration",
            "variable_declaration",
            "interface_declaration",
            "type_alias_declaration",
            "enum_declaration",
        }:
            return child
    return None


def _is_default_export(node: Any) -> bool:
    text = (node.text or b"").decode("utf-8", errors="replace").lstrip()
    return text.startswith("export default")


def _js_declaration_name(node: Any) -> str | None:
    name = _child_text(node, "identifier") or _child_text(node, "type_identifier")
    if name:
        return name
    for child in node.named_children:
        nested = _js_declaration_name(child)
        if nested:
            return nested
    return None


def _js_binding_names(node: Any) -> list[str]:
    names: list[str] = []
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type == "variable_declarator":
            ident = _child_text(current, "identifier")
            if ident:
                names.append(ident)
                continue
        stack.extend(reversed(list(current.named_children)))
    return names


def _js_import_key(body: str) -> str:
    compact = " ".join(body.split())
    return compact.rstrip(";")


def _python_import_key(body: str) -> str:
    return " ".join(body.split())


def _commonjs_export_name(node: Any, body: str) -> str | None:
    compact = " ".join(body.split())
    if compact.startswith("module.exports"):
        return "module.exports"
    if compact.startswith("exports."):
        left = compact.split("=", 1)[0].strip()
        return left
    # Walk assignment left-hand side when the text form is unusual.
    for child in node.named_children:
        if child.type == "assignment_expression":
            left = child.child_by_field_name("left")
            if left is None:
                continue
            left_text = (left.text or b"").decode("utf-8", errors="replace")
            if left_text == "module.exports" or left_text.startswith("exports."):
                return left_text
    return None


def _js_assignment_name(node: Any) -> str | None:
    for child in node.named_children:
        if child.type != "assignment_expression":
            continue
        left = child.child_by_field_name("left")
        if left is None:
            continue
        left_text = (left.text or b"").decode("utf-8", errors="replace")
        if left_text.isidentifier():
            return left_text
    return None


def _python_assignment_name(node: Any) -> str | None:
    for child in node.named_children:
        if child.type == "assignment":
            left = child.child_by_field_name("left")
            if left is None:
                continue
            return _python_target_name(left)
        if child.type == "augmented_assignment":
            left = child.child_by_field_name("left")
            if left is None:
                continue
            return _python_target_name(left)
    return None


def _python_target_name(node: Any) -> str | None:
    if node.type == "identifier":
        return (node.text or b"").decode("utf-8", errors="replace")
    if node.type in {"pattern_list", "tuple_pattern", "list_pattern", "tuple", "list"}:
        names = [
            (child.text or b"").decode("utf-8", errors="replace")
            for child in node.named_children
            if child.type == "identifier"
        ]
        if names:
            return ",".join(names)
    return None


def _child_text(node: Any, child_type: str) -> str | None:
    for child in node.children:
        if child.type == child_type and child.text:
            return str(child.text.decode("utf-8", errors="replace"))
    named = node.child_by_field_name("name")
    if named is not None and named.text:
        return str(named.text.decode("utf-8", errors="replace"))
    return None


def _first_identifier(node: Any) -> str | None:
    for child in node.named_children:
        if child.type in {"identifier", "type_identifier"} and child.text:
            return str(child.text.decode("utf-8", errors="replace"))
    return None


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _parse_python_stdlib(source: str) -> SymbolFile:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise SymbolParseError(f"python source has syntax errors: {exc}") from exc
    offsets = _line_offsets(source)
    chunks: list[tuple[str, str, int]] = []
    cursor = 0
    for node in tree.body:
        start_line = _python_node_start_line(node)
        end_line = node.end_lineno or node.lineno
        start = offsets[start_line - 1]
        end = offsets[end_line] if end_line < len(offsets) else len(source)
        leading = source[cursor:start]
        body = source[start:end]
        chunks.append((leading, body, end))
        cursor = end
    symbols: list[Symbol] = []
    seen: dict[str, int] = {}
    other_index = 0
    for leading, body, _end in chunks:
        kind, name, base_key = _classify_python_ast_body(body)
        if base_key.startswith("other:"):
            base_key = f"other:{other_index}"
            other_index += 1
        count = seen.get(base_key, 0)
        seen[base_key] = count + 1
        key = base_key if count == 0 else f"{base_key}#{count}"
        symbols.append(Symbol(key=key, kind=kind, name=name, body=body, leading=leading))
    trailer = source[cursor:]
    rendered = "".join(symbol.text for symbol in symbols) + trailer
    if rendered != source:
        raise SymbolParseError("python stdlib symbol extraction did not reconstruct source")
    return SymbolFile(
        language="python",
        source=source,
        symbols=tuple(symbols),
        trailer=trailer,
        backend="python-ast",
    )


def _python_node_start_line(node: ast.AST) -> int:
    decorator_list = getattr(node, "decorator_list", None)
    if decorator_list:
        first = decorator_list[0]
        lineno = getattr(first, "lineno", None)
        if isinstance(lineno, int):
            return lineno
    lineno = getattr(node, "lineno", 1)
    return int(lineno)


def _classify_python_ast_body(body: str) -> tuple[str, str | None, str]:
    try:
        tree = ast.parse(body)
    except SyntaxError:
        return "statement", None, f"other:{_short_hash(body)}"
    if not tree.body:
        return "statement", None, f"other:{_short_hash(body)}"
    node = tree.body[0]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return "function", node.name, f"function:{node.name}"
    if isinstance(node, ast.ClassDef):
        return "class", node.name, f"class:{node.name}"
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        key = _python_import_key(body)
        return "import", key, f"import:{key}"
    if isinstance(node, ast.Assign):
        names = [_ast_target_name(target) for target in node.targets]
        joined = ",".join(name for name in names if name)
        if joined:
            return "binding", joined, f"binding:{joined}"
    if isinstance(node, ast.AnnAssign):
        name = _ast_target_name(node.target)
        if name:
            return "binding", name, f"binding:{name}"
    return "statement", None, f"other:{_short_hash(body)}"


def _ast_target_name(target: ast.AST) -> str | None:
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, (ast.Tuple, ast.List)):
        names = [_ast_target_name(elt) for elt in target.elts]
        joined = ",".join(name for name in names if name)
        return joined or None
    return None


def _line_offsets(source: str) -> list[int]:
    offsets = [0]
    total = 0
    for line in source.splitlines(keepends=True):
        total += len(line)
        offsets.append(total)
    if not source.endswith("\n") and (not offsets or offsets[-1] != len(source)):
        offsets.append(len(source))
    if offsets[-1] != len(source):
        offsets.append(len(source))
    return offsets
