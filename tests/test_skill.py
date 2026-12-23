"""The skill this repository ships names only what the library has, and its version follows the package."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path

import pytest
from click.testing import CliRunner

import lib_gls_api
from lib_gls_api import ReturnLabels
from lib_gls_api.cli import cli
from lib_gls_api.commands.requests import ShipRequest

ROOT = Path(__file__).resolve().parent.parent
SKILL = (ROOT / "skills" / "gls-shipping" / "SKILL.md").read_text(encoding="utf-8")
# Claude Code keeps this much of a skill after a compaction; the rest would be gone.
KEPT_CHARACTERS = 19_800


def _blocks(language: str) -> list[str]:
    return re.findall(rf"```{language}\n(.*?)```", SKILL, re.DOTALL)


def test_the_plugin_has_the_version_of_the_package() -> None:
    plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert plugin["version"] == project["version"]


def test_every_name_the_skill_imports_is_public() -> None:
    imported = {
        alias.name
        for block in _blocks("python")
        for node in ast.walk(ast.parse(block))
        if isinstance(node, ast.ImportFrom) and node.module == "lib_gls_api"
        for alias in node.names
    }
    assert len(imported) > 10
    assert imported <= set(lib_gls_api.__all__)


def test_the_request_file_of_the_skill_is_valid() -> None:
    (text,) = _blocks("json")
    request = ShipRequest.model_validate_json(text)
    assert len(request.shipment.parcels) == 2
    # An unknown format is passed on to GLS, so a misspelt one would not be refused here.
    assert request.printing == ReturnLabels.zpl(dpi=300)


COMMAND_LINES = [line.split("#")[0].split() for block in _blocks("text") for line in block.splitlines() if line.startswith("lib-gls-api")]


@pytest.mark.parametrize("words", COMMAND_LINES, ids=" ".join)
def test_every_command_line_of_the_skill_uses_options_that_exist(words: list[str]) -> None:
    path = [words[1], words[2]] if words[1] == "parcelshops" else [words[1]]
    shown = CliRunner().invoke(cli, [*path, "--help"], env={"COLUMNS": "200"})
    assert shown.exit_code == 0
    for option in (word for word in words if word.startswith("--")):
        assert re.search(rf"{option}(?![\w-])", shown.output), option


def test_the_whole_skill_survives_a_compaction() -> None:
    assert len(SKILL) < KEPT_CHARACTERS
