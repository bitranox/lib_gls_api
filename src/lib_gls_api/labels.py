"""Save what GLS printed: each file whole, under a safe name, never over another by accident."""

from __future__ import annotations

import errno
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .adapters.files import atomic_create, atomic_write

if TYPE_CHECKING:
    from .models.created import CreatedShipment, PrintedDocument
    from .models.tracking import ProofOfDelivery

__all__ = ["SavedLabels", "save_document", "save_labels", "save_what_can_be_saved"]

_STEM = re.compile(r"[A-Za-z0-9_-]{1,100}")
_NOT_IN_A_STEM = re.compile(r"[^A-Za-z0-9_-]")
_LONGEST_STEM = 100
_TEMPORARY = ".tmp"


@dataclass(frozen=True, slots=True)
class SavedLabels:
    """The label files that were written, and those that were not.

    Attributes:
        files: The files, in the order of the documents.
        unsaved: The place of each document that has no file, counted from 0, and what went wrong.
    """

    files: tuple[Path, ...]
    unsaved: tuple[tuple[int, OSError], ...] = ()


def save_labels(created: CreatedShipment, directory: str | Path, *, stem: str | None = None, overwrite: bool = False) -> tuple[Path, ...]:
    """Write one file for each document of a shipment, named ``<stem>-<n><suffix>``.

    The suffix follows the content of the file, not the format GLS declares. A file is readable
    by its owner only, because a label holds a name and an address.

    Args:
        created: The answer of ``create_shipment`` or ``reprint_parcel``.
        directory: Where the files go; created when it is missing.
        stem: The start of each name, of letters, digits, ``_`` and ``-``; the first TrackID when None.
        overwrite: Replace files that exist.

    Returns:
        The files, in the order of the documents; empty when GLS sent none.

    Raises:
        ValueError: ``stem`` is no plain name.
        FileExistsError: A target exists and ``overwrite`` is false; nothing was written.
        OSError: A file cannot be written.
    """
    if stem is not None and _STEM.fullmatch(stem) is None:
        raise ValueError("stem must be 1 to 100 letters, digits, '_' or '-'")
    if not created.documents:
        return ()
    folder = Path(directory)
    targets = _targets(created, folder, stem=stem)
    if not overwrite:
        for target in targets:
            _refuse_existing(target)
    folder.mkdir(parents=True, exist_ok=True)
    contents = tuple(zip(targets, (document.data for document in created.documents), strict=True))
    if overwrite:
        for target, data in contents:
            atomic_write(target, chunks=(data,), suffix=_TEMPORARY)
    else:
        _create_all(contents)
    return targets


def save_what_can_be_saved(created: CreatedShipment, directory: Path, *, stem: str | None = None, overwrite: bool = False) -> SavedLabels:
    """Like :func:`save_labels`, but keep each file that could be written when another could not.

    For a caller that cannot hold on to ``created``: a file that is written is a label less to reprint.

    Args:
        created: The answer of ``create_shipment`` or ``reprint_parcel``.
        directory: Where the files go; created when it is missing.
        stem: The start of each name, checked by the caller; the first TrackID when None.
        overwrite: Replace files that exist.

    Returns:
        What was written and what was not.
    """
    write = atomic_write if overwrite else atomic_create
    files: list[Path] = []
    unsaved: list[tuple[int, OSError]] = []
    for place, (target, document) in enumerate(zip(_targets(created, directory, stem=stem), created.documents, strict=True)):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            write(target, chunks=(document.data,), suffix=_TEMPORARY)
        except OSError as error:
            unsaved.append((place, error))
        else:
            files.append(target)
    return SavedLabels(files=tuple(files), unsaved=tuple(unsaved))


def save_document(document: PrintedDocument | ProofOfDelivery, path: str | Path, *, overwrite: bool = False) -> Path:
    """Write one document, or a proof of delivery, to ``path``.

    Args:
        document: What to write.
        path: The file; its folder is created when it is missing.
        overwrite: Replace a file that exists.

    Returns:
        The file.

    Raises:
        FileExistsError: The file exists and ``overwrite`` is false.
        OSError: The file cannot be written.
    """
    target = Path(path)
    if not overwrite:
        _refuse_existing(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    write = atomic_write if overwrite else atomic_create
    write(target, chunks=(document.data,), suffix=_TEMPORARY)
    return target


def _targets(created: CreatedShipment, folder: Path, *, stem: str | None) -> tuple[Path, ...]:
    name = stem if stem is not None else _default_stem(created)
    return tuple(folder / f"{name}-{number}{document.suffix}" for number, document in enumerate(created.documents, start=1))


def _create_all(contents: tuple[tuple[Path, bytes], ...]) -> None:
    """Create every file, or none: one that appeared meanwhile takes back those already made."""
    made: list[Path] = []
    try:
        for target, data in contents:
            atomic_create(target, chunks=(data,), suffix=_TEMPORARY)
            made.append(target)
    except OSError:
        for target in made:
            target.unlink(missing_ok=True)
        raise


def _default_stem(created: CreatedShipment) -> str:
    # The TrackID comes from outside, so it must not choose the folder.
    first = next(iter(created.track_ids), "label")
    return _NOT_IN_A_STEM.sub("_", first)[:_LONGEST_STEM]


def _refuse_existing(target: Path) -> None:
    if target.exists() or target.is_symlink():
        raise FileExistsError(errno.EEXIST, "the file exists", str(target))
