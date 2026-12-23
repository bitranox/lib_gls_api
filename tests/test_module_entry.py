"""``python -m lib_gls_api`` runs the command line, with its exit codes."""

from __future__ import annotations

import runpy
import sys

import pytest


@pytest.mark.os_agnostic
def test_when_module_entry_returns_zero_the_story_matches_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """Module entry should successfully execute the info command."""
    monkeypatch.setattr(sys, "argv", ["lib_gls_api", "info"], raising=False)

    with pytest.raises(SystemExit) as exc:
        runpy.run_module("lib_gls_api.__main__", run_name="__main__")

    assert exc.value.code == 0


@pytest.mark.os_agnostic
def test_when_module_entry_meets_a_usage_error_it_exits_with_two(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Module entry should report a usage error and exit with 2, as the console script does."""
    monkeypatch.setattr(sys, "argv", ["lib_gls_api", "does-not-exist"], raising=False)

    with pytest.raises(SystemExit) as exc:
        runpy.run_module("lib_gls_api.__main__", run_name="__main__")

    assert exc.value.code == 2
    assert "No such command" in capsys.readouterr().err
