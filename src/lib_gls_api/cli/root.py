"""The root command group with the global options, ``info``, and the entry point :func:`main`."""

from __future__ import annotations

import codecs
import contextlib
import copy
import sys
from typing import TYPE_CHECKING, Protocol, runtime_checkable

import lib_cli_exit_tools
import rich_click as click

from .. import __init__conf__
from ..typed_click import option, version_option
from . import shipments, tracking
from .context import CLICK_CONTEXT_SETTINGS, EXIT_ERROR, EXIT_NO, CliContext, CliEnvironment
from .health import health
from .parcelshops import parcelshops

if TYPE_CHECKING:
    from collections.abc import Generator, Sequence

__all__ = ["cli", "cli_info", "main"]


@click.group(help=__init__conf__.title, context_settings=CLICK_CONTEXT_SETTINGS, invoke_without_command=True)
@version_option(
    version=__init__conf__.version,
    prog_name=__init__conf__.shell_command,
    message=f"{__init__conf__.shell_command} version {__init__conf__.version}",
)
@option("--profile", metavar="NAME", default=None, help="Read the configuration files of this profile")
@option(
    "--traceback/--no-traceback",
    is_flag=True,
    default=False,
    show_default=True,
    help="Show the full Python traceback of an unexpected error; a refused or failed GLS call prints one line either way",
)
@click.pass_context
def cli(ctx: click.Context, *, profile: str | None, traceback: bool) -> None:
    """Store the global options; print the help when no command is given.

    Args:
        ctx: The click context of the group.
        profile: The configuration profile to read.
        traceback: Whether an unexpected error shows its traceback.

    Examples:
        >>> from click.testing import CliRunner
        >>> result = CliRunner().invoke(cli, ["info"])
        >>> result.exit_code, "Info for lib_gls_api:" in result.output
        (0, True)
    """
    context = ctx.ensure_object(CliContext)
    context.profile = profile
    # main() restores the configuration after the run.
    lib_cli_exit_tools.config.traceback = traceback
    lib_cli_exit_tools.config.traceback_force_color = traceback
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


@cli.command("info", context_settings=CLICK_CONTEXT_SETTINGS)
def cli_info() -> None:
    """Print the package metadata; reads no configuration."""
    __init__conf__.print_info()


for _command in (health, *shipments.COMMANDS, *tracking.COMMANDS, parcelshops):
    cli.add_command(_command)


def _bound(environment: CliEnvironment | None) -> click.Group:
    """Return the root group itself, or a copy whose context starts with ``environment``."""
    if environment is None:
        return cli
    bound = copy.copy(cli)
    bound.context_settings = {**cli.context_settings, "obj": CliContext(environment=environment)}
    return bound


#: Encodings that can encode every character; a stream in any other one can meet text it lacks.
_UNICODE_ENCODINGS = frozenset({"utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le", "utf-32-be"})
#: Error handlers that raise on a character the encoding lacks (surrogateescape only spares lone surrogates).
_RAISING_ERRORS = frozenset({"strict", "surrogateescape"})


@runtime_checkable
class _TextStream(Protocol):
    """What :func:`_escaping_streams` reads and changes on a text stream."""

    @property
    def encoding(self) -> str: ...

    @property
    def errors(self) -> str | None: ...

    def reconfigure(self, *, errors: str | None = None) -> None: ...


def _reconfigurable(stream: object) -> _TextStream | None:
    return stream if isinstance(stream, _TextStream) else None


def _encodes_everything(encoding: str) -> bool:
    try:
        return codecs.lookup(encoding).name in _UNICODE_ENCODINGS
    except LookupError:
        return False


@contextlib.contextmanager
def _escaping_streams() -> Generator[None]:
    """While the command runs, let stdout and stderr write a character their encoding lacks as a backslash escape.

    On Windows a redirected stream uses the ANSI code page, so a street name in another alphabet
    would raise UnicodeEncodeError in the middle of the output of a shipment already created.
    """
    changed: list[tuple[_TextStream, str | None]] = []
    for stream in filter(None, map(_reconfigurable, (sys.stdout, sys.stderr))):
        if stream.errors in _RAISING_ERRORS and not _encodes_everything(stream.encoding):
            changed.append((stream, stream.errors))
            stream.reconfigure(errors="backslashreplace")
    try:
        yield
    finally:
        for stream, errors in changed:
            stream.reconfigure(errors=errors)


def _exit_code(error: BaseException) -> int:
    """Return the library's code for ``error``, but never the one that means "the answer is no"."""
    code = lib_cli_exit_tools.handle_cli_exception(error)
    return EXIT_ERROR if code == EXIT_NO and not isinstance(error, SystemExit) else code


def main(argv: Sequence[str] | None = None, *, environment: CliEnvironment | None = None) -> int:
    """Run the command line and return the exit code.

    Args:
        argv: The arguments; None reads ``sys.argv``.
        environment: Where the commands get their settings and their client; None for the layered
            configuration.

    Returns:
        0 for done or yes, 1 when the answer is no, 2 for an error; an unexpected exception gets
        the code ``lib_cli_exit_tools`` maps it to, or 2 where that would be 1.

    Examples:
        >>> main(["info"])  # doctest: +ELLIPSIS
        Info for lib_gls_api:
        ...
        0
    """
    with _escaping_streams(), lib_cli_exit_tools.config_overrides(traceback=False, traceback_force_color=False):
        return lib_cli_exit_tools.run_cli(_bound(environment), argv=argv, prog_name=__init__conf__.shell_command, exception_handler=_exit_code)
