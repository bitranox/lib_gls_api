"""Save the parcel shops of a country without holding them all."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from ..adapters.files import atomic_create, atomic_write, refuse_existing

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ..client import GlsClient, ParcelShopStream

__all__ = ["save_shops"]


def save_shops(client: GlsClient, country_code: str, target: str | Path, *, overwrite: bool) -> int:
    """Write every parcel shop of a country to a file, one JSON object per line.

    Args:
        client: The client.
        country_code: The country.
        target: The file; its folder is created when it is missing.
        overwrite: Replace a file that exists.

    Returns:
        The number of shops.

    Raises:
        FileExistsError: The file exists and ``overwrite`` is false; nothing was asked.
        GlsError: GLS gave no list, or one that cannot be read; no file is left.
        OSError: The file cannot be written.
    """
    path = Path(target)
    if not overwrite:
        refuse_existing(path)
    lines = _Lines()
    with client.open_parcel_shops(country_code) as shops:
        path.parent.mkdir(parents=True, exist_ok=True)
        write = atomic_write if overwrite else atomic_create
        write(path, chunks=lines.of(shops))
    return lines.count


class _Lines:
    """The lines of the file, counted while they are written."""

    def __init__(self) -> None:
        self.count = 0

    def of(self, shops: ParcelShopStream) -> Iterator[bytes]:
        for shop in shops:
            self.count += 1
            yield json.dumps(shop.model_dump(mode="json"), ensure_ascii=True).encode("ascii") + b"\n"
