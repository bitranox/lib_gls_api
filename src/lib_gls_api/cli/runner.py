"""What every command shares: the ``--json`` envelope, the exit codes and the error handling."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

import rich_click as click
from lib_layered_config import ConfigError
from pydantic import TypeAdapter, ValidationError

from ..commands.partial import PartialError
from ..composition import create_client
from ..domain.errors import FieldProblem, GlsError, Outcome, RequestValueError, problem_line
from ..models._base import RequestDate
from ..typed_click import option
from .context import CLICK_CONTEXT_SETTINGS, EXIT_ERROR, EXIT_NO, EXIT_YES, CliContext

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import date

    from ..client import GlsClient
    from ..config import GlsSettings

__all__ = ["COMMAND", "GlsCommand", "Result", "client_of", "day_of", "json_option", "run", "settings_of"]

_DAY = TypeAdapter(RequestDate)
#: Set in ``ctx.meta`` once a client exists, from when on a request may have left: what is then
#: known about it when something other than GLS fails. None for a command that changes nothing.
_OUTCOME = "lib_gls_api.outcome"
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


def client_of(ctx: click.Context, *, changes: bool) -> GlsClient:
    """Return a client built from the settings; the caller closes it.

    Args:
        ctx: The command's context.
        changes: Whether the command changes something at GLS.

    Returns:
        The client.
    """
    client = create_client(settings_of(ctx))
    ctx.meta[_OUTCOME] = Outcome.UNKNOWN if changes else None
    return client


def day_of(text: str) -> date:
    """Return the day of ``text`` (YYYY-MM-DD).

    Raises:
        RequestValueError: It is no day; the text is not repeated.
    """
    try:
        return _DAY.validate_python(text)
    except ValidationError:
        pass
    raise RequestValueError("date", problems=[FieldProblem(field="day", message="must be a date, YYYY-MM-DD")])


def run(ctx: click.Context, work: Callable[[], Result], *, as_json: bool) -> None:
    """Do the work of a command, print what came of it and leave with its exit code."""
    name = ctx.info_name or ""
    try:
        result = work()
    except PartialError as error:
        failure = _failure(error) | {"outcome": str(error.outcome)}
        _report_failure(name, failure, data=error.data, as_json=as_json)
    except GlsError as error:
        _report_failure(name, _failure(error), data=None, as_json=as_json)
    except click.UsageError as error:
        if not as_json:
            raise
        _report_failure(name, {"type": "UsageError", "message": error.format_message()}, data=None, as_json=as_json)
    except (OSError, ValueError, ConfigError) as error:
        # ConfigError: a configuration file cannot be read. Without a client nothing was sent; with one, a failure that is no GlsError says nothing about GLS.
        outcome = cast("Outcome | None", ctx.meta.get(_OUTCOME, Outcome.NOT_SENT))
        failure = _invalid(error) if isinstance(error, ValidationError) else _failure(error)
        known = {} if outcome is None else {"outcome": str(outcome)}
        _report_failure(name, failure | known, data=None, as_json=as_json)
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


def _invalid(error: ValidationError) -> dict[str, object]:
    # str(error) would repeat the values; name each field and what is wrong with it instead.
    lines = error.errors(include_url=False, include_input=False, include_context=False)
    problems = [problem_line(line["loc"], message=line["msg"], empty="<request>") for line in lines]
    return {"type": "RequestValueError", "message": "; ".join(map(str, problems))}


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
