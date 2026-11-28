"""YAML reading/writing with SDLC-friendly defaults.

Dates and timestamps are kept as strings (PyYAML would otherwise turn
``2026-11-29`` into ``datetime.date``), so artifacts round-trip unchanged and
schemas can validate them with a pattern.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

_TIMESTAMP_TAG = "tag:yaml.org,2002:timestamp"


# libyaml's C parser when available (same safe semantics, much faster).
_BaseLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class _SdlcLoader(_BaseLoader):  # type: ignore[misc,valid-type]  # untyped base
    """Safe loader without implicit timestamp resolution."""


_SdlcLoader.yaml_implicit_resolvers = {
    first_char: [(tag, regexp) for tag, regexp in resolvers if tag != _TIMESTAMP_TAG]
    for first_char, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


class YamlError(Exception):
    """A YAML document could not be read or parsed."""

    def __init__(self, path: Path, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def load_yaml_text(text: str) -> Any:
    return yaml.load(text, Loader=_SdlcLoader)  # noqa: S506 - _SdlcLoader is a SafeLoader


def load_yaml_file(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise YamlError(path, f"cannot read file: {exc.strerror or exc}") from exc
    try:
        return load_yaml_text(text)
    except yaml.YAMLError as exc:
        raise YamlError(path, f"invalid YAML: {exc}") from exc


def write_text_file(path: Path, text: str) -> None:
    """Write UTF-8 text with LF line endings on every platform.

    Artifacts must be byte-identical across Windows and POSIX so that hashes and
    schema-copy comparisons are stable.
    """
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def write_yaml_file(path: Path, data: Any) -> None:
    write_text_file(path, dump_yaml(data))


def dump_yaml(data: Any) -> str:
    text: str = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)
    return text
