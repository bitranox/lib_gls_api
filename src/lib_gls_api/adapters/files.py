"""Replace a file whole: write a temporary file beside it, then rename it over the target."""

from __future__ import annotations

import contextlib
import errno
import os
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from collections.abc import Iterable

__all__ = ["atomic_create", "atomic_write", "refuse_existing"]


def refuse_existing(target: Path) -> None:
    """Refuse a target that exists before the work for it begins; a link to nowhere exists too.

    Raises:
        FileExistsError: The target exists.
    """
    if target.exists() or target.is_symlink():
        raise FileExistsError(errno.EEXIST, "the file exists", str(target))


def atomic_write(target: Path, *, chunks: Iterable[bytes]) -> None:
    """Write ``chunks`` to ``target`` through a temporary file beside it.

    The temporary file (``.<target name>.<random>.tmp``) gets a fresh random name and is
    created exclusively (never through a link someone planted). On POSIX it is mode 0600,
    readable by its owner only, and the replaced target takes that mode. On Windows the mode
    sets no access list: the file takes its folder's, on every Python release.
    Two writes of one target never mix their bytes; on Windows, a write whose replace meets
    another write's replace of the same target raises ``PermissionError`` and leaves the
    other's complete file in place. A failure leaves the previous target untouched and no
    temporary file behind. The content is on the disk before the target carries its name, so a
    power cut leaves the old file or the new one, never an empty one.

    Args:
        target: The file to replace.
        chunks: The new content.

    Raises:
        OSError: The folder cannot be written, or reading ``chunks`` or the rename failed.

    Examples:
        >>> import tempfile
        >>> folder = Path(tempfile.mkdtemp())
        >>> atomic_write(folder / "a.txt", chunks=[b"ab", b"c"])
        >>> [(path.name, path.read_bytes()) for path in folder.iterdir()]
        [('a.txt', b'abc')]
    """
    temporary, handle = _temporary(target)
    try:
        _fill(handle, chunks)
        temporary.replace(target)
        _keep_name(target.parent)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_create(target: Path, *, chunks: Iterable[bytes]) -> None:
    """Like :func:`atomic_write`, but never over an existing file, also one that appears meanwhile.

    The temporary file is published with a hard link, which fails when the target exists. A file
    system without hard links gets the target created exclusively and copied into, so there a
    power cut during the copy can leave an incomplete file under the target's name.

    Args:
        target: The file to create.
        chunks: The content.

    Raises:
        FileExistsError: The target exists.
        OSError: The folder cannot be written, or reading ``chunks`` failed.
    """
    temporary, handle = _temporary(target)
    try:
        _fill(handle, chunks)
        try:
            os.link(temporary, target)
        except FileExistsError:
            raise
        except OSError:
            _copy_into_new(temporary, target)
        _keep_name(target.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _temporary(target: Path) -> tuple[Path, int]:
    # mkstemp: O_CREAT | O_EXCL (O_NOFOLLOW where the OS has it), binary, mode 0600, a random
    # name; each write, also of one target from two threads, writes its own file.
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    return Path(name), handle


def _fill(handle: int, chunks: Iterable[bytes]) -> None:
    with os.fdopen(handle, "wb") as out:
        for chunk in chunks:
            out.write(chunk)
        _to_disk(out)


def _to_disk(out: BinaryIO) -> None:
    out.flush()
    os.fsync(out.fileno())


def _keep_name(folder: Path) -> None:
    """Write the folder's entries to the disk where the system allows it.

    The file itself is complete by now, so a system that cannot do this (Windows opens no folder)
    is no failure.
    """
    with contextlib.suppress(OSError):
        handle = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)


def _copy_into_new(source: Path, target: Path) -> None:
    handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    complete = False
    try:
        with os.fdopen(handle, "wb") as out, source.open("rb") as data:
            shutil.copyfileobj(data, out)
            _to_disk(out)
        complete = True
    finally:
        if not complete:
            target.unlink(missing_ok=True)
