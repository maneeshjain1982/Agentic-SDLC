"""A small, dependency-free validator for a JSON-Schema subset.

Supported keywords
------------------
Assertions: ``$ref``, ``type``, ``enum``, ``const``, ``pattern``, ``minLength``,
``minimum``, ``maximum``, ``required``, ``properties``, ``additionalProperties``,
``items``, ``minItems``, ``uniqueItems``, ``anyOf``.
Annotations (ignored during validation): ``$id``, ``$defs``, ``$comment``,
``title``, ``description``, ``default``, ``examples``.

Any other keyword makes the schema invalid (``SchemaDefinitionError``) so that a
schema can never silently claim a constraint that is not enforced.

References have the form ``<schema-id>#/$defs/<name>`` (cross-document),
``#/$defs/<name>`` (same document) or ``<schema-id>#`` (whole document).
``$ref`` may only be combined with annotation keywords.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdlc_harness.yamlio import YamlError, load_yaml_file

BUILTIN_SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"
SCHEMA_SUFFIX = ".schema.yaml"

ANNOTATION_KEYWORDS = frozenset(
    {"$id", "$defs", "$comment", "title", "description", "default", "examples"}
)
ASSERTION_KEYWORDS = frozenset(
    {
        "$ref",
        "type",
        "enum",
        "const",
        "pattern",
        "minLength",
        "minimum",
        "maximum",
        "required",
        "properties",
        "additionalProperties",
        "items",
        "minItems",
        "uniqueItems",
        "anyOf",
    }
)
SUPPORTED_KEYWORDS = ANNOTATION_KEYWORDS | ASSERTION_KEYWORDS
TYPE_NAMES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})

Schema = Mapping[str, Any]


class SchemaDefinitionError(Exception):
    """A schema document itself is malformed or uses unsupported features."""


@dataclass(frozen=True)
class SchemaError:
    """One validation failure: where in the instance, and what is wrong."""

    location: str
    message: str

    def __str__(self) -> str:
        return f"{self.location}: {self.message}"


def _is_type(value: Any, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "null":
        return value is None
    raise SchemaDefinitionError(f"unknown type {type_name!r}")


def _type_name(value: Any) -> str:
    for name in ("null", "boolean", "integer", "number", "string", "array", "object"):
        if _is_type(value, name):
            return name
    return type(value).__name__


def _equal(a: Any, b: Any) -> bool:
    """Equality that does not conflate booleans with 0/1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    return bool(a == b)


_DOCUMENT_CACHE: dict[tuple[Any, ...], dict[str, dict[str, Any]]] = {}


def load_schema_documents(directory: Path) -> dict[str, dict[str, Any]]:
    """Read every ``*.schema.yaml`` in ``directory``, keyed by ``$id``.

    Results are cached per directory and invalidated when any file's size or
    modification time changes. Callers must treat the documents as read-only.
    """
    paths = sorted(directory.glob(f"*{SCHEMA_SUFFIX}"))
    signature = (
        str(directory.resolve()),
        *((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in paths),
    )
    cached = _DOCUMENT_CACHE.get(signature)
    if cached is None:
        cached = _read_schema_documents(paths)
        _DOCUMENT_CACHE[signature] = cached
    return dict(cached)


def _read_schema_documents(paths: list[Path]) -> dict[str, dict[str, Any]]:
    documents: dict[str, dict[str, Any]] = {}
    for path in paths:
        try:
            doc = load_yaml_file(path)
        except YamlError as exc:
            raise SchemaDefinitionError(str(exc)) from exc
        if not isinstance(doc, dict):
            raise SchemaDefinitionError(f"{path}: a schema document must be a mapping")
        expected = path.name[: -len(SCHEMA_SUFFIX)]
        if doc.get("$id") != expected:
            raise SchemaDefinitionError(
                f"{path}: $id {doc.get('$id')!r} must equal the file name stem {expected!r}"
            )
        documents[expected] = doc
    return documents


class SchemaRegistry:
    """A set of named schema documents that may reference each other."""

    def __init__(self, documents: Mapping[str, Mapping[str, Any]]) -> None:
        self._documents: dict[str, Mapping[str, Any]] = dict(documents)
        for name, doc in self._documents.items():
            self._check_definition(doc, name, f"{name}#")

    @classmethod
    def from_directory(cls, directory: Path) -> SchemaRegistry:
        documents = load_schema_documents(directory)
        if not documents:
            raise SchemaDefinitionError(f"no *{SCHEMA_SUFFIX} files found in {directory}")
        return cls(documents)

    @classmethod
    def builtin(cls) -> SchemaRegistry:
        return cls.from_directory(BUILTIN_SCHEMA_DIR)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._documents))

    def document(self, name: str) -> Schema:
        return self._documents[name]

    def validate(self, name: str, instance: Any) -> list[SchemaError]:
        """Validate ``instance`` against schema ``name``; return all errors found."""
        if name not in self._documents:
            raise KeyError(f"unknown schema {name!r}")
        errors: list[SchemaError] = []
        self._validate(self._documents[name], instance, "$", name, errors)
        return errors

    # -- definition checking -------------------------------------------------

    def _check_definition(self, schema: Any, doc: str, where: str) -> None:
        if not isinstance(schema, dict):
            raise SchemaDefinitionError(f"{where}: a schema must be a mapping")
        unknown = sorted(set(schema) - SUPPORTED_KEYWORDS)
        if unknown:
            raise SchemaDefinitionError(f"{where}: unsupported keyword(s) {', '.join(unknown)}")
        if "$ref" in schema:
            if set(schema) & (ASSERTION_KEYWORDS - {"$ref"}):
                raise SchemaDefinitionError(f"{where}: $ref cannot be combined with assertions")
            self._resolve(schema["$ref"], doc)
        if "type" in schema:
            types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
            bad = [t for t in types if t not in TYPE_NAMES]
            if bad:
                raise SchemaDefinitionError(f"{where}: unknown type(s) {bad}")
        if "pattern" in schema:
            try:
                re.compile(schema["pattern"])
            except (re.error, TypeError) as exc:
                raise SchemaDefinitionError(f"{where}: invalid pattern: {exc}") from exc
        if "enum" in schema and not isinstance(schema["enum"], list):
            raise SchemaDefinitionError(f"{where}: enum must be a list")
        if "required" in schema and not (
            isinstance(schema["required"], list)
            and all(isinstance(k, str) for k in schema["required"])
        ):
            raise SchemaDefinitionError(f"{where}: required must be a list of strings")
        for container in ("properties", "$defs"):
            for key, sub in (schema.get(container) or {}).items():
                self._check_definition(sub, doc, f"{where}/{container}/{key}")
        if "items" in schema:
            self._check_definition(schema["items"], doc, f"{where}/items")
        additional = schema.get("additionalProperties")
        if isinstance(additional, dict):
            self._check_definition(additional, doc, f"{where}/additionalProperties")
        elif additional is not None and not isinstance(additional, bool):
            raise SchemaDefinitionError(f"{where}: additionalProperties must be bool or schema")
        for index, sub in enumerate(schema.get("anyOf") or []):
            self._check_definition(sub, doc, f"{where}/anyOf/{index}")

    def _resolve(self, ref: Any, current_doc: str) -> tuple[Schema, str]:
        if not isinstance(ref, str) or "#" not in ref:
            raise SchemaDefinitionError(f"invalid $ref {ref!r} (expected '<schema>#/<pointer>')")
        doc_name, _, pointer = ref.partition("#")
        doc_name = doc_name or current_doc
        node: Any = self._documents.get(doc_name)
        if node is None:
            raise SchemaDefinitionError(f"unresolvable $ref {ref!r}: unknown schema {doc_name!r}")
        for part in (p for p in pointer.split("/") if p):
            if not isinstance(node, dict) or part not in node:
                raise SchemaDefinitionError(f"unresolvable $ref {ref!r} in schema {current_doc!r}")
            node = node[part]
        if not isinstance(node, dict):
            raise SchemaDefinitionError(f"$ref {ref!r} does not point to a schema")
        return node, doc_name

    # -- instance validation -------------------------------------------------

    def _validate(
        self, schema: Schema, instance: Any, loc: str, doc: str, errors: list[SchemaError]
    ) -> None:
        if "$ref" in schema:
            target, target_doc = self._resolve(schema["$ref"], doc)
            self._validate(target, instance, loc, target_doc, errors)
            return

        if "type" in schema:
            types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
            if not any(_is_type(instance, t) for t in types):
                expected = " or ".join(types)
                errors.append(SchemaError(loc, f"expected {expected}, got {_type_name(instance)}"))
                return  # further checks would only produce noise

        if "const" in schema and not _equal(instance, schema["const"]):
            errors.append(SchemaError(loc, f"must be {schema['const']!r}"))
        if "enum" in schema and not any(_equal(instance, v) for v in schema["enum"]):
            allowed = ", ".join(repr(v) for v in schema["enum"])
            errors.append(SchemaError(loc, f"{instance!r} is not one of: {allowed}"))

        if isinstance(instance, str):
            if "minLength" in schema and len(instance) < schema["minLength"]:
                errors.append(SchemaError(loc, f"must have at least {schema['minLength']} chars"))
            if "pattern" in schema and not re.search(schema["pattern"], instance):
                errors.append(
                    SchemaError(loc, f"{instance!r} does not match pattern {schema['pattern']!r}")
                )

        if _is_type(instance, "number"):
            if "minimum" in schema and instance < schema["minimum"]:
                errors.append(SchemaError(loc, f"must be >= {schema['minimum']}"))
            if "maximum" in schema and instance > schema["maximum"]:
                errors.append(SchemaError(loc, f"must be <= {schema['maximum']}"))

        if isinstance(instance, dict):
            self._validate_object(schema, instance, loc, doc, errors)

        if isinstance(instance, list):
            self._validate_array(schema, instance, loc, doc, errors)

        if "anyOf" in schema:
            branches = schema["anyOf"]
            if not any(self._matches(branch, instance, loc, doc) for branch in branches):
                errors.append(SchemaError(loc, "does not match any allowed alternative (anyOf)"))

    def _validate_object(
        self,
        schema: Schema,
        instance: dict[Any, Any],
        loc: str,
        doc: str,
        errors: list[SchemaError],
    ) -> None:
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(SchemaError(loc, f"missing required property {key!r}"))
        properties: Mapping[str, Any] = schema.get("properties") or {}
        additional = schema.get("additionalProperties", True)
        for key, value in instance.items():
            child = f"{loc}.{key}"
            if key in properties:
                self._validate(properties[key], value, child, doc, errors)
            elif additional is False:
                errors.append(SchemaError(loc, f"unexpected property {key!r}"))
            elif isinstance(additional, dict):
                self._validate(additional, value, child, doc, errors)

    def _validate_array(
        self, schema: Schema, instance: list[Any], loc: str, doc: str, errors: list[SchemaError]
    ) -> None:
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(SchemaError(loc, f"must have at least {schema['minItems']} item(s)"))
        if schema.get("uniqueItems"):
            for index, item in enumerate(instance):
                if any(_equal(item, earlier) for earlier in instance[:index]):
                    errors.append(SchemaError(f"{loc}[{index}]", f"duplicate item {item!r}"))
        if "items" in schema:
            for index, item in enumerate(instance):
                self._validate(schema["items"], item, f"{loc}[{index}]", doc, errors)

    def _matches(self, schema: Schema, instance: Any, loc: str, doc: str) -> bool:
        probe: list[SchemaError] = []
        self._validate(schema, instance, loc, doc, probe)
        return not probe
