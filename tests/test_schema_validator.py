"""Unit tests for the JSON-Schema-subset validator (independent of SDLC schemas)."""

from __future__ import annotations

from typing import Any

import pytest

from sdlc_harness.model.schema import SchemaDefinitionError, SchemaRegistry


def _errors(schema: dict[str, Any], instance: Any, **extra: dict[str, Any]) -> list[str]:
    registry = SchemaRegistry({"s": {"$id": "s", **schema}, **extra})
    return [str(e) for e in registry.validate("s", instance)]


@pytest.mark.parametrize(
    ("type_name", "good", "bad"),
    [
        ("string", "x", 1),
        ("integer", 3, 3.5),
        ("integer", 3, True),  # booleans are not integers
        ("number", 2.5, "2.5"),
        ("boolean", False, 0),
        ("array", [], {}),
        ("object", {}, []),
        ("null", None, 0),
    ],
)
def test_type_checks(type_name: str, good: Any, bad: Any) -> None:
    assert _errors({"type": type_name}, good) == []
    assert _errors({"type": type_name}, bad) != []


def test_type_union() -> None:
    schema = {"type": ["number", "string"]}
    assert _errors(schema, 1) == []
    assert _errors(schema, "a") == []
    assert _errors(schema, [1]) == ["$: expected number or string, got array"]


def test_required_properties_and_additional() -> None:
    schema = {
        "type": "object",
        "required": ["a"],
        "additionalProperties": False,
        "properties": {"a": {"type": "integer"}},
    }
    assert _errors(schema, {"a": 1}) == []
    assert _errors(schema, {}) == ["$: missing required property 'a'"]
    assert _errors(schema, {"a": 1, "b": 2}) == ["$: unexpected property 'b'"]
    assert _errors(schema, {"a": "x"}) == ["$.a: expected integer, got string"]


def test_additional_properties_schema() -> None:
    schema = {"type": "object", "additionalProperties": {"type": "integer"}}
    assert _errors(schema, {"x": 1}) == []
    assert _errors(schema, {"x": "no"}) == ["$.x: expected integer, got string"]


def test_enum_const_and_boolean_strictness() -> None:
    assert _errors({"enum": ["A", "B"]}, "A") == []
    assert _errors({"enum": ["A", "B"]}, "C") == ["$: 'C' is not one of: 'A', 'B'"]
    assert _errors({"enum": [1]}, True) != []  # True must not satisfy enum [1]
    assert _errors({"const": "x"}, "x") == []
    assert _errors({"const": "x"}, "y") == ["$: must be 'x'"]


def test_string_and_number_bounds() -> None:
    assert _errors({"type": "string", "pattern": "^A-\\d+$"}, "A-12") == []
    assert _errors({"type": "string", "pattern": "^A-\\d+$"}, "B-1") != []
    assert _errors({"type": "string", "minLength": 1}, "") != []
    assert _errors({"type": "integer", "minimum": 1, "maximum": 3}, 0) == ["$: must be >= 1"]
    assert _errors({"type": "integer", "minimum": 1, "maximum": 3}, 4) == ["$: must be <= 3"]


def test_arrays() -> None:
    schema = {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"type": "string"}}
    assert _errors(schema, ["a", "b"]) == []
    assert _errors(schema, []) == ["$: must have at least 1 item(s)"]
    assert _errors(schema, ["a", "a"]) == ["$[1]: duplicate item 'a'"]
    assert _errors(schema, ["a", 2]) == ["$[1]: expected string, got integer"]


def test_any_of() -> None:
    schema = {"anyOf": [{"type": "string"}, {"type": "integer", "minimum": 0}]}
    assert _errors(schema, "x") == []
    assert _errors(schema, 1) == []
    assert _errors(schema, -1) == ["$: does not match any allowed alternative (anyOf)"]


def test_local_and_cross_document_refs() -> None:
    lib = {"$id": "lib", "$defs": {"id": {"type": "string", "pattern": "^X-"}}}
    schema = {
        "$defs": {"local": {"type": "integer"}},
        "type": "object",
        "properties": {"a": {"$ref": "lib#/$defs/id"}, "b": {"$ref": "#/$defs/local"}},
    }
    assert _errors(schema, {"a": "X-1", "b": 2}, lib=lib) == []
    errors = _errors(schema, {"a": "Y", "b": "z"}, lib=lib)
    assert errors == [
        "$.a: 'Y' does not match pattern '^X-'",
        "$.b: expected integer, got string",
    ]


def test_nested_ref_resolves_relative_to_target_document() -> None:
    lib = {
        "$id": "lib",
        "$defs": {"outer": {"$ref": "#/$defs/inner"}, "inner": {"type": "boolean"}},
    }
    assert _errors({"$ref": "lib#/$defs/outer"}, True, lib=lib) == []
    assert _errors({"$ref": "lib#/$defs/outer"}, 1, lib=lib) != []


def test_whole_document_ref() -> None:
    item = {"$id": "item", "type": "object", "required": ["id"]}
    assert _errors({"$ref": "item#"}, {"id": 1}, item=item) == []
    assert _errors({"$ref": "item#"}, {}, item=item) == ["$: missing required property 'id'"]


@pytest.mark.parametrize(
    ("schema", "fragment"),
    [
        ({"format": "date"}, "unsupported keyword"),
        ({"type": "text"}, "unknown type"),
        ({"pattern": "("}, "invalid pattern"),
        ({"$ref": "missing#/$defs/x"}, "unknown schema"),
        ({"$ref": "#/$defs/nope"}, "unresolvable"),
        ({"$ref": "#/$defs/x", "type": "string", "$defs": {"x": {}}}, "cannot be combined"),
        ({"properties": {"a": {"oneOf": []}}}, "unsupported keyword"),
        ({"additionalProperties": "no"}, "additionalProperties"),
    ],
)
def test_invalid_schema_definitions_fail_loudly(schema: dict[str, Any], fragment: str) -> None:
    with pytest.raises(SchemaDefinitionError, match=fragment):
        SchemaRegistry({"s": {"$id": "s", **schema}})


def test_unknown_schema_name() -> None:
    with pytest.raises(KeyError):
        SchemaRegistry({"s": {"$id": "s"}}).validate("other", {})
