from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from sdlc_harness.model.schema import SchemaRegistry
from sdlc_harness.paths import SdlcPaths

FIXTURES = Path(__file__).parent / "fixtures"
AUTH_REPO = FIXTURES / "auth_repo"

# Fixture repositories contain their own tests; never collect them here.
collect_ignore_glob = ["fixtures/*"]


@pytest.fixture(scope="session")
def registry() -> SchemaRegistry:
    return SchemaRegistry.builtin()


@pytest.fixture
def auth_repo(tmp_path: Path) -> SdlcPaths:
    """A writable copy of the authentication scenario repository."""
    destination = tmp_path / "repo"
    shutil.copytree(AUTH_REPO, destination)
    return SdlcPaths(destination)
