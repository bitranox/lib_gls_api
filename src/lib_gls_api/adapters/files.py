"""Replace a file whole: write a temporary file beside it, then rename it over the target."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["atomic_create", "atomic_write"]


def atomic_write(target: Path, *, chunks: Iterable[bytes], suffix: str) -> int:
    """Write ``chunks`` to ``target`` through a temporary file beside it; return the byte count.

    The temporary file (``.<target name>.<random><suffix>``) gets a fresh random name and is
    created exclusively (never through a link someone planted). On POSIX it is mode 0600,
    readable by its owner only, and the replaced target takes that mode. On Windows the mode
    sets no access list: the file takes its folder's, on every Python release.
    Two writes of one target never mix their bytes; on Windows, a write whose replace meets
    another write's replace of the same target raises ``PermissionError`` and leaves the
    other's complete file in place. A failure leaves the previous target untouched and no
    temporary file behind.

    Args:
        target: The file to replace.
        chunks: The new content.
        suffix: The temporary file's name ending, such as ``".tmp"``.

    Returns:
        The number of bytes written.

    Raises:
        OSError: The folder cannot be written, or reading ``chunks`` or the rename failed.

    Examples:
        >>> import tempfile
        >>> folder = Path(tempfile.mkdtemp())
        >>> atomic_write(folder / "a.txt", chunks=[b"ab", b"c"], suffix=".tmp")
        3
        >>> sorted(path.name for path in folder.iterdir())
        ['a.txt']
    """
    temporary, handle = _temporary(target, suffix=suffix)
    try:
        written = _fill(handle, chunks)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return written


def atomic_create(target: Path, *, chunks: Iterable[bytes], suffix: str) -> int:
    """Like :func:`atomic_write`, but never over an existing file, also one that appears meanwhile.

    The temporary file is published with a hard link, which fails when the target exists. A file
    system without hard links gets the target created exclusively and copied into.

    Args:
        target: The file to create.
        chunks: The content.
        suffix: The temporary file's name ending.

    Returns:
        The number of bytes written.

    Raises:
        FileExistsError: The target exists.
        OSError: The folder cannot be written, or reading ``chunks`` failed.
    """
    temporary, handle = _temporary(target, suffix=suffix)
    try:
        written = _fill(handle, chunks)
        try:
            os.link(temporary, target)
        except FileExistsError:
            raise
        except OSError:
            _copy_into_new(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return written


def _temporary(target: Path, *, suffix: str) -> tuple[Path, int]:
    # mkstemp: O_CREAT | O_EXCL (O_NOFOLLOW where the OS has it), binary, mode 0600, a random
    # name; each write, also of one target from two threads, writes its own file.
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=suffix)
    return Path(name), handle


def _fill(handle: int, chunks: Iterable[bytes]) -> int:
    written = 0
    with os.fdopen(handle, "wb") as out:
        for chunk in chunks:
            out.write(chunk)
            written += len(chunk)
    return written


def _copy_into_new(source: Path, target: Path) -> None:
    handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    complete = False
    try:
        with os.fdopen(handle, "wb") as out, source.open("rb") as data:
            shutil.copyfileobj(data, out)
        complete = True
    finally:
        if not complete:
            target.unlink(missing_ok=True)
