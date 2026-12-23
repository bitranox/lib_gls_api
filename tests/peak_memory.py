"""Prints how much memory reading one answer takes, as a program of its own: ``peak_memory.py CASE MIB``.

The high-water mark of the process is reset just before the reading, so what was used earlier does
not hide anything. Linux only.
"""

from __future__ import annotations

import base64
import contextlib
import ctypes
import logging
import re
import sys
from pathlib import Path

from lib_gls_api.models._base import AnswerFormatError, AnswerModel, read_answer
from lib_gls_api.models.created import CreatedShipment
from lib_gls_api.models.parcelshops import ParcelShop
from lib_gls_api.models.tracking import TrackedParcels

_MIB = 1024 * 1024
_PARCEL = b'"ParcelData":[{"TrackID":"ABCD1234"}]'


def _filled(start: bytes, *, entry: bytes, end: bytes, size: int) -> bytes:
    return start + (entry + b",") * ((size - len(start) - len(end)) // (len(entry) + 1)) + entry + end


def _label(size: int, *, line: bytes) -> bytes:
    text = base64.b64encode(b"%PDF" + bytes(range(256)) * (size * 3 // 4 // 256))
    lines = line.join(text[start : start + 76] for start in range(0, len(text), 76))
    return b"{" + _PARCEL + b',"PrintData":[{"Data":"' + lines + b'"}]}'


#: What is read, the text before the entries, one entry, the text after them.
_LISTS: dict[str, tuple[type[AnswerModel], bytes, bytes]] = {
    "rows, wrong type": (TrackedParcels, b'{"UnitItems":[', b"0"),
    "rows, empty": (TrackedParcels, b'{"UnitItems":[', b"{}"),
    "rows, as many as allowed": (TrackedParcels, b'{"UnitItems":[', b"{}" + b" " * 62),
    "files, wrong type": (CreatedShipment, b"{" + _PARCEL + b',"PrintData":[', b"0"),
    "files, empty": (CreatedShipment, b"{" + _PARCEL + b',"PrintData":[', b"{}"),
    "days, wrong type": (ParcelShop, b'{"ParcelShopID":"1","WorkingDay":[', b"0"),
    "days, empty": (ParcelShop, b'{"ParcelShopID":"1","WorkingDay":[', b"{}"),
}
_LINE_BREAKS = {"label": b"", "label in lines": rb"\r\n"}


def _case(name: str, size: int) -> tuple[type[AnswerModel], bytes]:
    if name in _LINE_BREAKS:
        return CreatedShipment, _label(size, line=_LINE_BREAKS[name])
    kind, start, entry = _LISTS[name]
    return kind, _filled(start, entry=entry, end=b"]}", size=size)


def _status(name: str) -> int:
    found = re.search(rf"^{name}:\s+([0-9]+) kB", Path("/proc/self/status").read_text(encoding="utf-8"), re.MULTILINE)
    assert found is not None
    return int(found[1]) * 1024


def main() -> None:
    """Read the answer and print the growth as a multiple of its size."""
    logging.disable(logging.CRITICAL)
    kind, body = _case(sys.argv[1], int(sys.argv[2]) * _MIB)
    # What building the answer left behind would be used again and hide the growth.
    with contextlib.suppress(AttributeError):
        ctypes.CDLL(None).malloc_trim(0)
    Path("/proc/self/clear_refs").write_text("5", encoding="utf-8")
    before = _status("VmRSS")
    with contextlib.suppress(AnswerFormatError):
        read_answer(kind, body)
    print((_status("VmHWM") - before) / len(body))


if __name__ == "__main__":
    main()
