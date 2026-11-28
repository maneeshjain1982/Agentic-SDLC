"""Static facts about Python source, via the standard-library ``ast`` module.

Deterministic evidence for the graph and the guardians: which modules a file
imports, which tests it defines and which top-level symbols it defines.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable


def parse(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def imported_modules(source: str) -> set[str]:
    """Absolute module names imported by ``source`` (``from a import b`` yields a and a.b)."""
    tree = parse(source)
    if tree is None:
        return set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def resolve_module(module: str, files: Iterable[str] | set[str]) -> list[str]:
    """Repository files that implement ``module`` (``a.b`` -> ``a/b.py`` or ``a/b/__init__.py``)."""
    available = files if isinstance(files, set) else set(files)
    base = module.replace(".", "/")
    return [c for c in (f"{base}.py", f"{base}/__init__.py") if c in available]


def defined_tests(source: str) -> set[str]:
    """Test identifiers: ``test_x`` and ``TestClass::test_x`` (pytest naming)."""
    tree = parse(source)
    if tree is None:
        return set()
    tests: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
            "test"
        ):
            tests.add(node.name)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for member in node.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and (
                    member.name.startswith("test")
                ):
                    tests.add(f"{node.name}::{member.name}")
    return tests


def defined_symbols(source: str) -> set[str]:
    """Top-level function and class names (and methods as ``Class.method``)."""
    tree = parse(source)
    if tree is None:
        return set()
    symbols: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            symbols.add(node.name)
        elif isinstance(node, ast.ClassDef):
            symbols.add(node.name)
            for member in node.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                    symbols.add(f"{node.name}.{member.name}")
    return symbols
