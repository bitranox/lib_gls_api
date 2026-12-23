"""What every command reads from click's context object, and the exit codes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..config import get_config, load_settings

if TYPE_CHECKING:
    from collections.abc import Callable

    from ..config import GlsSettings

__all__ = ["CLICK_CONTEXT_SETTINGS", "EXIT_ERROR", "EXIT_NO", "EXIT_YES", "CliContext", "CliEnvironment"]

#: Done, or the answer is yes.
EXIT_YES = 0
#: The call worked and the answer is no.
EXIT_NO = 1
#: Bad input, a configuration error, or a failed call.
EXIT_ERROR = 2

CLICK_CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}


def _layered_settings(profile: str | None) -> GlsSettings:
    return load_settings(get_config(profile=profile))


@dataclass(frozen=True, slots=True)
class CliEnvironment:
    """Where the commands get their settings; tests hand in their own.

    Attributes:
        load: Returns the settings of a profile.
    """

    load: Callable[[str | None], GlsSettings] = _layered_settings


@dataclass(slots=True)
class CliContext:
    """The typed ``ctx.obj``.

    Attributes:
        profile: The configuration profile to read, or None.
        environment: Where the commands get their settings.
    """

    profile: str | None = None
    environment: CliEnvironment = field(default_factory=CliEnvironment)
