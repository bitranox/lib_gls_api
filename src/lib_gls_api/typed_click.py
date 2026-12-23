"""Strictly-typed wrappers for rich_click's partially-typed decorators.

rich_click ships ``py.typed``, but its ``option``, ``argument`` and ``version_option``
decorators are typed with a partially-unknown return, so the strict type checker
reports ``reportUnknownMemberType`` at every call site. click's own decorators
are fully typed, but they default the parameter class to ``click.Option`` rather
than rich_click's ``RichOption``, which would change help rendering.

This module forwards to rich_click's decorators (so ``RichOption``/``RichArgument``
are still used at runtime) through a typed ``Protocol``: the ``cast`` is a no-op
at runtime, and the wrappers keep rich_click's public signatures, so no rule needs
to be silenced anywhere.

Other click members (``command``, ``group``, ``echo``, ``Context``, ``Path`` ...)
type cleanly and are still used directly as ``click.X`` at call sites.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Protocol, TypeAlias, cast

import rich_click as click

# Click decorators turn a command function (or another decorator's result) into a
# wrapped callable. ``Any`` is fully known to the type checker, so this alias stays
# clean and works both as ``@option(...)`` and as a value collected into a list.
# ``TypeAlias`` states the intent explicitly, so a checker reports a malformed
# alias here rather than silently treating it as an ordinary assignment.
_CommandDecorator: TypeAlias = Callable[[Callable[..., Any]], Callable[..., Any]]


class _RichClickDecorators(Protocol):
    """rich_click's decorator surface, declared with complete types."""

    option: Callable[..., _CommandDecorator]
    argument: Callable[..., _CommandDecorator]
    version_option: Callable[..., _CommandDecorator]


# ``cast`` is type-only; at runtime these forward to rich_click's own decorators,
# so ``RichOption``/``RichArgument`` behavior is unchanged.
_click = cast("_RichClickDecorators", click)


if TYPE_CHECKING:
    _NumberType: TypeAlias = click.ParamType[int | float]
else:
    _NumberType = click.ParamType  # generic only since click 8.5


class _PlainNumber(_NumberType):
    """A number written with the digits 0 to 9 only: ``int`` and ``float`` also read ``1_0`` as 10."""

    def __init__(self, *, name: str, pattern: str, read: Callable[[str], int | float], rule: str) -> None:
        self.name = name
        self._pattern = re.compile(pattern)
        self._read = read
        self._rule = rule

    def convert(self, value: Any, param: click.Parameter | None, ctx: click.Context | None) -> int | float:
        """Return the number, or report a usage error."""
        text = str(value)
        if self._pattern.fullmatch(text) is None:
            self.fail(f"{text!r} is not {self._rule}", param, ctx)
        return self._read(text)


PLAIN_INT = _PlainNumber(name="integer", pattern=r"[+-]?[0-9]{1,18}", read=int, rule="a whole number")
PLAIN_FLOAT = _PlainNumber(name="float", pattern=r"[+-]?([0-9]{1,18}(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]{1,2})?", read=float, rule="a number such as 48.2")


def option(*param_decls: str, **attrs: Any) -> _CommandDecorator:
    """Typed wrapper over :func:`rich_click.option`. See module docstring."""
    return _click.option(*param_decls, **attrs)


def argument(*param_decls: str, **attrs: Any) -> _CommandDecorator:
    """Typed wrapper over :func:`rich_click.argument`. See module docstring."""
    return _click.argument(*param_decls, **attrs)


def version_option(*param_decls: str, **attrs: Any) -> _CommandDecorator:
    """Typed wrapper over :func:`rich_click.version_option`. See module docstring."""
    return _click.version_option(*param_decls, **attrs)


__all__ = ["argument", "option", "version_option"]
