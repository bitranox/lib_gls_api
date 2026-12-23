"""Reads one long JSON list element by element, without holding the list.

A JSON parser wants the whole text. This scanner only finds where each element ends; the caller
parses the elements one at a time. It follows strings, escapes and brackets on the bytes, looks at
each byte a fixed number of times, and gives the same rows wherever the pieces are cut.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, cast

from ..adapters.wire import read_json
from ..domain.errors import FieldProblem
from ._base import AnswerFormatError, as_fields

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

__all__ = ["read_rows"]

_IN_TEXT = re.compile(rb'["\\]')
_OUTSIDE = re.compile(rb'["{}\[\],]')
_LONGEST_KEY = 200
_ROW_DEPTH = 2


def _refused(message: str, *, field: str = "<answer>") -> AnswerFormatError:
    return AnswerFormatError([FieldProblem(field=field, message=message)])


class _RowScanner:
    """Splits ``{"<key>": [row, row], ...}`` into its rows and the text around them.

    The text around the rows is kept and parsed at the end: it is what shows that the list was
    closed and nothing is broken outside it.
    """

    def __init__(self, *, key: str, max_row_bytes: int) -> None:
        self._key = key
        self._opens = re.compile(rb'(?<!\\)"' + re.escape(key.encode()) + rb'"\s*:\s*$', re.IGNORECASE)
        self._most = max_row_bytes
        self._frame = bytearray()
        self._row = bytearray()
        self._depth = 0
        self._in_text = False
        self._escaped = False
        self._in_list = False
        self._in_single = False
        self._count = 0

    def feed(self, piece: bytes) -> Iterator[bytes]:
        """Take the next bytes and yield each row that ends in them."""
        position = 0
        while position < len(piece):
            if self._escaped:
                self._escaped = False
                self._keep(piece[position : position + 1])
                position += 1
                continue
            found = (_IN_TEXT if self._in_text else _OUTSIDE).search(piece, position)
            if found is None:
                self._keep(piece[position:])
                return
            self._keep(piece[position : found.start()])
            position = found.end()
            if self._mark(found.group()):
                yield self._taken()

    def finish(self) -> None:
        """Check that the text was complete.

        Raises:
            AnswerFormatError: It ended early, or is no JSON object with the list in it.
        """
        if self._depth or self._in_text:
            raise _refused(f"ends early, after {self._count} complete entries", field=self._key)
        try:
            frame = read_json(bytes(self._frame))
        except ValueError:
            frame = None
        if not isinstance(frame, dict):
            raise _refused("is not a JSON object")
        fields = as_fields(cast("object", frame), self._key)
        if self._key not in fields:
            raise _refused("is missing", field=self._key)
        if not self._count and fields[self._key] not in (None, []):
            raise _refused("is not a list", field=self._key)

    def _keep(self, data: bytes) -> None:
        inside = self._in_list or self._in_single
        target = self._row if inside else self._frame
        if len(target) + len(data) > self._most:
            what = f"entry {self._count} is" if inside else "the text around the list is"
            raise _refused(f"{what} larger than {self._most} bytes", field=self._key)
        target += data

    def _mark(self, mark: bytes) -> bool:
        """Follow one structural byte; return whether it ended a row."""
        if self._in_text:
            self._keep(mark)
            self._escaped = mark == b"\\"
            self._in_text = self._escaped
            return False
        if mark == b'"':
            self._keep(mark)
            self._in_text = True
            return False
        if mark in b"{[":
            return self._open(mark)
        return self._separate() if mark == b"," else self._close(mark)

    def _open(self, mark: bytes) -> bool:
        if self._depth == 1 and self._opens.search(self._frame[-_LONGEST_KEY:]):
            if mark == b"[":
                self._keep(mark)
                self._in_list = True
            else:  # one entry without a list around it
                self._frame += b"0"
                self._in_single = True
                self._keep(mark)
        else:
            self._keep(mark)
        self._depth += 1
        return False

    def _separate(self) -> bool:
        if not self._in_list or self._depth != _ROW_DEPTH:
            self._keep(b",")
            return False
        self._need_row()
        # The frame gets a stand-in for the row, so that "[1,]" stays the mistake it is.
        self._frame += b"" if self._frame.endswith(b",") else b"0,"
        return True

    def _close(self, mark: bytes) -> bool:
        self._depth -= 1
        if self._in_single and self._depth == 1:
            self._keep(mark)
            self._in_single = False
            return True
        if not self._in_list or self._depth != 1:
            self._keep(mark)
            return False
        if mark != b"]":
            raise _refused(f"entry {self._count} is not closed", field=self._key)
        self._in_list = False
        blank = not self._row.strip()
        if blank and self._frame.endswith(b","):
            self._need_row()
        self._keep(b"]" if blank else b"0]")
        return not blank

    def _need_row(self) -> None:
        if not self._row.strip():
            raise _refused(f"entry {self._count} is empty", field=self._key)

    def _taken(self) -> bytes:
        row = bytes(self._row).strip()
        self._row.clear()
        self._count += 1
        return row


def read_rows(pieces: Iterable[bytes], *, key: str, max_row_bytes: int) -> Iterator[bytes]:
    """Yield the JSON text of each entry of the list under ``key``.

    The key is found in any letter case. A null list has no entries; without the key the text is no
    such list. A list that ends early raises after the entries before
    the cut, so a reader never takes it for a complete one.

    Args:
        pieces: The JSON text of the outer object, cut anywhere.
        key: The key of the list.
        max_row_bytes: The most bytes one entry may have, and the most the text around the list may.

    Yields:
        The entries, not parsed.

    Raises:
        AnswerFormatError: The text is no such object, ends early, or has an entry that is too large.

    Examples:
        >>> list(read_rows([b'{"Shop": [{"id"', b': 1}, 2]}'], key="Shop", max_row_bytes=100))
        [b'{"id": 1}', b'2']
    """
    scanner = _RowScanner(key=key, max_row_bytes=max_row_bytes)
    for piece in pieces:
        yield from scanner.feed(piece)
    scanner.finish()
