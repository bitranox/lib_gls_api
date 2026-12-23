"""Run a request that returns labels, and save them without losing the parcel numbers."""

from __future__ import annotations

import errno
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..domain.errors import FieldProblem, Outcome, RequestValueError
from ..domain.text import loggable
from ..labels import save_labels
from ..models.services import PickAndReturnService, PickAndShipService
from ..models.shipments import ReturnLabels
from .partial import PartialError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from ..models.created import CreatedShipment
    from .requests import ShipRequest

__all__ = ["Expected", "LabelTarget", "LabelsNotSavedError", "shown_shipment"]

_STEM = re.compile(r"[A-Za-z0-9_-]{1,100}")
_SUFFIXES = r"\.(pdf|png|zpl|bin)"


class LabelsNotSavedError(PartialError):
    """GLS made the parcels, but their files could not be written.

    Attributes:
        data: The answer without the label bytes, so the parcel numbers are not lost.
    """

    def __init__(self, data: dict[str, object], *, cause: Exception, track_ids: tuple[str, ...]) -> None:
        """Create the error."""
        again = " or ".join(f"reprint --track-id {loggable(track_id)}" for track_id in track_ids[:1])
        advice = f"; get a new label with: {again}" if again else ""
        message = f"GLS made the parcels, but the labels were not saved: {cause}. Do not repeat the request{advice}"
        super().__init__(data, message=message, outcome=Outcome.COMPLETED)


def _reprints(track_ids: Sequence[str]) -> str:
    return " and ".join(f"reprint --track-id {loggable(track_id)}" for track_id in track_ids)


@dataclass(frozen=True, slots=True)
class Expected:
    """What an answer should hold.

    Attributes:
        parcels: The number of parcels asked for, or None when it is not known.
        labels: Whether label files were asked for.
    """

    parcels: int | None = None
    labels: bool = True

    @classmethod
    def of(cls, asked: ShipRequest) -> Expected:
        """Return what the answer to ``asked`` should hold.

        GLS sends no label back for its own printers, nor where the driver brings the label along.
        """
        printed_here = asked.printing is None or isinstance(asked.printing, ReturnLabels)
        wanted = asked.return_options is None or asked.return_options.print_data
        brought = any(isinstance(service, (PickAndShipService, PickAndReturnService)) for service in asked.shipment.services)
        return cls(parcels=len(asked.shipment.parcels), labels=printed_here and wanted and not brought)

    def missing(self, created: CreatedShipment) -> list[str]:
        """Return in words what ``created`` lacks."""
        found: list[str] = []
        if self.parcels is not None and len(created.parcels) < self.parcels:
            found.append(f"GLS named {len(created.parcels)} of {self.parcels} parcels; look the others up by your reference before you repeat anything")
        if self.labels and created.unreadable_documents:
            # Nothing in the answer says to which parcel a file belongs.
            only = len(created.parcels) == 1
            again = _reprints(created.track_ids) if only else "reprint --track-id with the parcel that has no label"
            found.append(f"{created.unreadable_documents} label file(s) from GLS cannot be read; get a new label with: {again}")
        elif self.labels and not created.documents:
            found.append(f"GLS sent no label; get one with: {_reprints(created.track_ids)}")
        return found


def shown_shipment(created: CreatedShipment) -> dict[str, object]:
    """Return a created shipment as JSON values, without the bytes of its files."""
    return created.model_dump(mode="json", exclude={"documents": {"__all__": {"data"}}})


class LabelTarget:
    """The folder labels go to, checked before the request is sent."""

    def __init__(self, directory: str, *, stem: str | None, overwrite: bool, operation: str) -> None:
        """Create the folder and make sure the files can be written.

        Args:
            directory: Where the files go.
            stem: The start of each name, or None for the TrackID.
            overwrite: Replace files that exist.
            operation: The command, for the error.

        Raises:
            RequestValueError: ``stem`` is no plain name.
            FileExistsError: A file of this stem exists.
            OSError: The folder cannot be written.
        """
        if stem is not None and _STEM.fullmatch(stem) is None:
            problem = FieldProblem(field="stem", message="must be 1 to 100 letters, digits, '_' or '-'")
            raise RequestValueError(operation, problems=[problem])
        self._folder = Path(directory)
        self._stem = stem
        self._overwrite = overwrite
        self._folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=self._folder):
            pass
        if stem is not None and not overwrite:
            self._refuse_taken(stem)

    def keep(self, make: Callable[[], CreatedShipment], *, expected: Expected) -> tuple[dict[str, object], list[str]]:
        """Send the request, save its files and return what to show.

        Args:
            make: Sends the request.
            expected: What the answer should hold.

        Returns:
            The answer without the label bytes, with the paths under ``files``; and in words what it lacks.

        Raises:
            LabelsNotSavedError: The request was carried out, but a file could not be written.
        """
        created = make()
        shown: dict[str, object] = {"track_ids": list(created.track_ids)}
        try:
            shown = shown_shipment(created)
            paths = save_labels(created, self._folder, stem=self._stem, overwrite=self._overwrite)
        except Exception as error:  # whatever fails here, the parcels exist and must be named
            raise LabelsNotSavedError(shown, cause=error, track_ids=created.track_ids) from error
        return shown | {"files": [str(path) for path in paths]}, expected.missing(created)

    def _refuse_taken(self, stem: str) -> None:
        taken = re.compile(re.escape(stem) + "-[0-9]+" + _SUFFIXES)
        for path in self._folder.iterdir():
            if taken.fullmatch(path.name):
                raise FileExistsError(errno.EEXIST, "the file exists", str(path))
