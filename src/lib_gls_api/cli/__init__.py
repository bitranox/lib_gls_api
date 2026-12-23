"""The command line on rich-click: the root group, ``info`` and :func:`main`.

The commands that talk to GLS live in :mod:`lib_gls_api.cli.shipments`,
:mod:`lib_gls_api.cli.tracking` and :mod:`lib_gls_api.cli.parcelshops`; what they share (the
``--json`` envelope, the exit codes, the error handling) is in :mod:`lib_gls_api.cli.runner`.

Signal handling, the rendering of an unexpected exception and its exit code are delegated to
``lib_cli_exit_tools``.
"""

from __future__ import annotations

from .root import cli, main

__all__ = ["cli", "main"]
