"""The root command group with the global options, ``info``, and the entry point :func:`main`."""

import copy
lazy from collections.abc import Sequence

import lib_cli_exit_tools
import rich_click as click

from .. import __init__conf__
from ..typed_click import option, version_option
from . import shipments, tracking
from .context import CLICK_CONTEXT_SETTINGS, EXIT_ERROR, EXIT_NO, CliContext, CliEnvironment
from .health import health
from .parcelshops import parcelshops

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
    with lib_cli_exit_tools.config_overrides(traceback=False, traceback_force_color=False):
        return lib_cli_exit_tools.run_cli(_bound(environment), argv=argv, prog_name=__init__conf__.shell_command, exception_handler=_exit_code)
