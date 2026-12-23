"""The live tests reach only a test system, never skip over a wrong setting, and see the real configuration.

Pytest itself runs in a child process here, because the rules are about how it runs a marked test.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from live_guard import names_a_test_system

pytestmark = pytest.mark.os_agnostic

_HERE = Path(__file__).parent
_PROBE = """
import os
from pathlib import Path

import pytest

SEEN = "LIB_GLS_API___GLS__CONTACT_ID"


@pytest.mark.integration
def test_integration_sees_the_machine():
    assert os.environ.get(SEEN) == "from-the-machine"
    assert Path.cwd() == Path(__file__).parent
    assert os.environ["XDG_CONFIG_HOME"] == str(Path(__file__).parent)


def test_plain_does_not():
    assert SEEN not in os.environ
    assert Path.cwd() != Path(__file__).parent
    assert os.environ["XDG_CONFIG_HOME"] != str(Path(__file__).parent)
"""


def _pytest(*argv: str, cwd: Path, **variables: str) -> subprocess.CompletedProcess[str]:
    kept = {name: value for name, value in os.environ.items() if not name.upper().startswith(("LIB_GLS_API", "PYTEST", "COV_"))}
    command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rs", *argv]
    return subprocess.run(command, cwd=cwd, env=kept | variables, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)  # noqa: S603 - pytest itself, with arguments of this file


@pytest.mark.parametrize(
    ("host", "allowed"),
    [
        ("sandbox.example.com", True),
        ("api-sandbox.example.com", True),
        ("shipit-test01.example.com", True),
        ("test.example.com", True),
        ("TEST.example.com", True),
        ("latest.example.com", False),
        ("contest.example.com", False),
        ("tester.example.com", False),
        ("sandbox1.example.com", False),
        ("test01a.example.com", False),
        ("shipit.example.com", False),
    ],
)
def test_only_a_whole_word_names_a_test_system(host: str, *, allowed: bool) -> None:
    assert names_a_test_system(f"https://{host}:8443/test/sandbox") is allowed


def test_an_address_without_a_host_is_no_test_system() -> None:
    assert not names_a_test_system("")


@pytest.mark.parametrize("base_url", [{}, {"LIB_GLS_API___GLS__BASE_URL": "http://127.0.0.1:9"}], ids=["not set", "no test system"])
def test_a_live_run_with_an_unusable_address_fails(base_url: dict[str, str], tmp_path: Path) -> None:
    roots = dict.fromkeys(("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "XDG_CONFIG_DIRS", "APPDATA", "LOCALAPPDATA", "ProgramData"), str(tmp_path))

    done = _pytest(str(_HERE / "test_live.py"), "-m", "integration", "-n0", "--no-cov", cwd=tmp_path, LIB_GLS_API_LIVE="1", **roots, **base_url)

    assert done.returncode == 1, done.stdout + done.stderr
    # Every live test stops at the guard, however many there are.
    collected = re.search(r"collected ([1-9][0-9]*) items", done.stdout)
    assert collected is not None, done.stdout
    assert re.search(rf"= {collected[1]} errors in ", done.stdout), done.stdout
    assert "does not name a sandbox or test system" in done.stdout


def test_only_an_integration_test_sees_the_configuration_of_the_machine(tmp_path: Path) -> None:
    for name in ("conftest.py", "live_report.py"):
        shutil.copy(_HERE / name, tmp_path / name)
    (tmp_path / "test_probe.py").write_text(_PROBE, encoding="utf-8")

    done = _pytest("test_probe.py", cwd=tmp_path, LIB_GLS_API___GLS__CONTACT_ID="from-the-machine", XDG_CONFIG_HOME=str(tmp_path))

    assert "2 passed" in done.stdout, done.stdout + done.stderr
