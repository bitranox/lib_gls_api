"""What every command shares: the ``--json`` envelope, the exit codes and the error handling."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

import rich_click as click

from ..commands.labels import LabelsNotSavedError
from ..composition import create_client
from ..domain.errors import GlsError, Outcome
from ..typed_click import option
from .context import CLICK_CONTEXT_SETTINGS, EXIT_ERROR, EXIT_NO, EXIT_YES, CliContext

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from ..client import GlsClient
    from ..config import GlsSettings

__all__ = ["COMMAND", "GlsCommand", "Result", "client_of", "json_option", "run", "settings_of"]

_ERROR_FIELDS = ("operation", "status", "code", "field", "outcome", "references")


@dataclass(frozen=True, slots=True)
class Result:
    """What a command found.

    Attributes:
        data: JSON values.
        no: The call worked and the answer is no.
        skipped: The checks that could not run.
        warnings: What a person should know; printed to stderr.
    """

    data: object = None
    no: bool = False
    skipped: Sequence[str] = ()
    warnings: Sequence[str] = ()


class GlsCommand(click.RichCommand):
    """A command whose usage errors use the envelope too, when ``--json`` was asked for."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        """Parse ``args``; report a usage error as JSON when ``--json`` is among them."""
        wanted = "--json" in args
        try:
            return super().parse_args(ctx, args)
        except click.UsageError as error:
            if not wanted:
                raise
            failure: dict[str, object] = {"type": "UsageError", "message": error.format_message()}
            _print_envelope(ctx.info_name or "", ok=False, data=None, skipped=(), error=failure)
        ctx.exit(EXIT_ERROR)


json_option = option("--json", "as_json", is_flag=True, default=False, help="Print one JSON object instead of text")


def settings_of(ctx: click.Context) -> GlsSettings:
    """Return the settings of the chosen profile."""
    context = ctx.ensure_object(CliContext)
    return context.environment.load(context.profile)


def client_of(ctx: click.Context) -> GlsClient:
    """Return a client built from the settings; the caller closes it."""
    return create_client(settings_of(ctx))


def run(ctx: click.Context, work: Callable[[], Result], *, as_json: bool) -> None:
    """Do the work of a command, print what came of it and leave with its exit code."""
    name = ctx.info_name or ""
    try:
        result = work()
    except LabelsNotSavedError as error:
        failure = _failure(error) | {"outcome": str(Outcome.COMPLETED)}
        _report_failure(name, failure, data=error.data, as_json=as_json)
    except GlsError as error:
        _report_failure(name, _failure(error), data=None, as_json=as_json)
    except click.UsageError as error:
        if not as_json:
            raise
        _report_failure(name, {"type": "UsageError", "message": error.format_message()}, data=None, as_json=as_json)
    except (OSError, ValueError) as error:
        # Raised before anything was sent: files, options and request values.
        _report_failure(name, _failure(error) | {"outcome": str(Outcome.NOT_SENT)}, data=None, as_json=as_json)
    else:
        for warning in result.warnings:
            click.echo(f"warning: {_printable(warning)}", err=True)
        if as_json:
            _print_envelope(name, ok=True, data=result.data, skipped=result.skipped, error=None)
        else:
            for line in _lines(result.data):
                click.echo(line)
        ctx.exit(EXIT_NO if result.no else EXIT_YES)
    ctx.exit(EXIT_ERROR)


def _failure(error: Exception) -> dict[str, object]:
    found: dict[str, object] = {"type": type(error).__name__, "message": str(error)}
    for key in _ERROR_FIELDS:
        value = getattr(error, key, None)
        if isinstance(value, tuple):
            found[key] = [str(item) for item in cast("tuple[object, ...]", value)]
        elif value is not None:
            found[key] = value if isinstance(value, int) else str(value)
    return found


def _report_failure(name: str, failure: dict[str, object], *, data: object, as_json: bool) -> None:
    if as_json:
        _print_envelope(name, ok=False, data=data, skipped=(), error=failure)
        return
    click.echo(f"error: {_printable(str(failure['message']))}", err=True)
    for line in _lines(data):
        click.echo(line, err=True)


def _print_envelope(command: str, *, ok: bool, data: object, skipped: Sequence[str], error: dict[str, object] | None) -> None:
    envelope: dict[str, Any] = {"ok": ok, "command": command, "data": data, "skipped": list(skipped)}
    if error is not None:
        envelope["error"] = error
    click.echo(json.dumps(envelope, ensure_ascii=True))


def _printable(text: str) -> str:
    # Text from GLS or a file must not drive the terminal.
    return "".join(char if char.isprintable() else "?" for char in text)


def _lines(value: object, indent: str = "") -> list[str]:
    """Return JSON values as indented ``key: value`` lines; empty values are left out."""
    found: list[str] = []
    if isinstance(value, dict):
        pairs = [(f"{key}:", item) for key, item in cast("dict[str, object]", value).items()]
    elif isinstance(value, list):
        pairs = [("-", item) for item in cast("list[object]", value)]
    else:
        return [] if value is None else [indent + _printable(str(value))]
    for label, item in pairs:
        if item is None or item in ("", [], {}):
            continue
        if isinstance(item, (dict, list)):
            below = _lines(cast("object", item), indent + "  ")
            if below:
                found += [indent + _printable(label), *below]
        else:
            found.append(f"{indent}{_printable(label)} {_printable(str(item))}")
    return found


#: What every command of this command line is declared with.
COMMAND: dict[str, Any] = {"cls": GlsCommand, "context_settings": CLICK_CONTEXT_SETTINGS}
