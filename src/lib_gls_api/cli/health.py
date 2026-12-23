"""The ``health`` command."""

from __future__ import annotations

import rich_click as click

from ..commands.health import check_health
from ..composition import create_transport
from .runner import COMMAND, Result, json_option, run, settings_of

__all__ = ["health"]


@click.command("health", **COMMAND)
@json_option
@click.pass_context
def health(ctx: click.Context, *, as_json: bool) -> None:
    """Check that GLS is reached and the login works. It does not prove the contact ID may ship."""

    def work() -> Result:
        settings = settings_of(ctx)
        report = check_health(create_transport(settings), info_path=settings.info_path)
        return Result(report.data, skipped=report.skipped, warnings=report.warnings)

    run(ctx, work, as_json=as_json)
