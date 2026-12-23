"""What every command reads from click's context object, and the exit codes."""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["CLICK_CONTEXT_SETTINGS", "EXIT_ERROR", "EXIT_NO", "EXIT_YES", "CliContext", "CliEnvironment"]

#: Done, or the answer is yes.
EXIT_YES = 0
#: The call worked and the answer is no.
EXIT_NO = 1
#: Bad input, a configuration error, or a failed call.
EXIT_ERROR = 2

CLICK_CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}


@dataclass(frozen=True, slots=True)
class CliEnvironment:
    """Where the commands get their settings and their client; tests hand in their own."""


@dataclass(slots=True)
class CliContext:
    """The typed ``ctx.obj``.

    Attributes:
        profile: The configuration profile to read, or None.
        environment: Where the commands get their settings and their client.
    """

    profile: str | None = None
    environment: CliEnvironment = field(default_factory=CliEnvironment)
