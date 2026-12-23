"""Shared pytest fixtures for CLI and module-entry tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from lib_gls_api.config import get_config

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

#: Which platforms each ``os_*`` marker lets a test run on. Registering a marker in pyproject only
#: silences pytest's unknown-marker warning; without this table a marked test runs everywhere.
_PLATFORM_MARKERS: dict[str, Callable[[str], bool]] = {
    "os_windows": lambda platform: platform == "win32",
    "os_linux": lambda platform: platform.startswith("linux"),
    "os_posix": lambda platform: platform != "win32",
}


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Skip a test whose ``os_*`` marker names a platform other than the running one."""
    for name, runs_on in _PLATFORM_MARKERS.items():
        if item.get_closest_marker(name) is not None and not runs_on(sys.platform):
            pytest.skip(f"marked {name}; this is {sys.platform}")


#: Every variable that names a place lib_layered_config reads a layer from.
_CONFIG_ROOTS = (
    "HOME",
    "USERPROFILE",
    "XDG_CONFIG_HOME",
    "XDG_CONFIG_DIRS",
    "APPDATA",
    "LOCALAPPDATA",
    "ProgramData",
    "LIB_LAYERED_CONFIG_ETC",
    "LIB_LAYERED_CONFIG_PROGRAMDATA",
    "LIB_LAYERED_CONFIG_MAC_APP_ROOT",
)


@pytest.fixture(autouse=True)
def isolated_configuration(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Keep the machine's own configuration out: every layer root, the ``.env`` search and ``GLS`` variables.

    Tests marked ``integration`` are the exception: they read the real configuration.
    """
    get_config.cache_clear()
    if request.node.get_closest_marker("integration") is None:
        _hide_the_machine(tmp_path_factory.mktemp("config"), monkeypatch)
    yield Path.cwd()
    get_config.cache_clear()


def _hide_the_machine(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _CONFIG_ROOTS:
        place = root / name.lower()
        place.mkdir()
        monkeypatch.setenv(name, str(place))
    for name in [name for name in os.environ if name.upper().startswith("LIB_GLS_API___")]:
        monkeypatch.delenv(name)
    work = root / "work"
    work.mkdir()
    monkeypatch.chdir(work)
