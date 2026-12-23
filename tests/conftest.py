"""Shared pytest fixtures for CLI and module-entry tests."""

import os
from pathlib import Path
lazy from collections.abc import Generator, Iterator

import pytest
from live_report import add_what_gls_sent

from lib_gls_api.config import get_config


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> Generator[None, object, object]:
    """Let a failed live test show what GLS sent."""
    try:
        return (yield)
    except Exception as error:
        if item.get_closest_marker("integration") is not None:
            add_what_gls_sent(error)
        raise


#: Every variable that names a place lib_layered_config reads a layer from.
_CONFIG_ROOTS = (
    "HOME",
    "XDG_CONFIG_HOME",
    "XDG_CONFIG_DIRS",
    "LIB_LAYERED_CONFIG_ETC",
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
