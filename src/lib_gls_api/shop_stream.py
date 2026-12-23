"""The parcel shops of a country, read one by one: the list is too large to hold."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .domain.errors import UnexpectedResponseError
from .models._base import AnswerFormatError, Unread, parse_answer, read_value
from .models._rows import read_rows
from .models.parcelshops import ParcelShop

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator
    from contextlib import AbstractContextManager
    from types import TracebackType
    from typing import Self

    from .application.operations import OperationRequest
    from .application.ports import GlsTransport

__all__ = ["ParcelShopStream"]

_LIST = "ParcelShop"


class ParcelShopStream:
    """An iterator of :class:`ParcelShop` inside a ``with`` block.

    The request is sent on entry, the answer goes into a temporary file, and leaving the block
    deletes it. A list that breaks raises after the shops before the break, and keeps raising,
    so it is never taken for a complete one.
    """

    def __init__(self, transport: GlsTransport, request: OperationRequest, *, max_shop_bytes: int) -> None:
        """Prepare the request; nothing is sent.

        Args:
            transport: Sends the request.
            request: The operation.
            max_shop_bytes: The most bytes one shop may have.
        """
        self._transport = transport
        self._request = request
        self._max_shop_bytes = max_shop_bytes
        self._download: AbstractContextManager[Iterable[bytes]] | None = None
        self._shops: Iterator[ParcelShop] | None = None
        self._failure: UnexpectedResponseError | None = None
        self._unread = Unread()

    def __enter__(self) -> Self:
        """Send the request.

        Returns:
            The stream.

        Raises:
            GlsError: There is no successful answer.
            OSError: The temporary file cannot be written, for example on a full disk.
        """
        download = self._transport.download(self._request)
        pieces = download.__enter__()
        self._download, self._failure, self._unread = download, None, Unread()
        self._shops = self._read(pieces)
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        """Delete the temporary file, and log what could not be read in the shops."""
        self._unread.log()
        download, self._download, self._shops = self._download, None, None
        if download is not None:
            download.__exit__(kind, error, trace)

    def __iter__(self) -> Self:
        """Return the stream."""
        return self

    def __next__(self) -> ParcelShop:
        """Return the next shop.

        Raises:
            RuntimeError: The stream is used outside its ``with`` block.
            UnexpectedResponseError: The list is broken here.
        """
        if self._shops is None:
            raise RuntimeError("read the parcel shops inside the with block of the stream")
        if self._failure is not None:
            raise self._failure
        try:
            return next(self._shops)
        except UnexpectedResponseError as error:
            self._failure = error
            raise

    def _read(self, pieces: Iterable[bytes]) -> Iterator[ParcelShop]:
        try:
            for index, row in enumerate(read_rows(pieces, key=_LIST, max_row_bytes=self._max_shop_bytes)):
                if row.strip() == b"null":
                    continue  # as in every other list of an answer
                yield _shop(row, index, unread=self._unread)
            return
        except AnswerFormatError as error:
            problems = error.problems
        raise UnexpectedResponseError(self._request.spec.name, problems=problems)


def _shop(row: bytes, index: int, *, unread: Unread) -> ParcelShop:
    return read_value(ParcelShop, parse_answer(row, at=f"{_LIST}.{index}"), at=(_LIST, index), unread=unread)
