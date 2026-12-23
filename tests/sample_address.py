"""One invented address, as a caller writes it and as GLS receives it."""

from __future__ import annotations

from typing import Any

from lib_gls_api import Address

ADDRESS_WIRE = {"Name1": "Erika Example", "CountryCode": "AT", "ZIPCode": "1010", "City": "Vienna", "Street": "Sample Street 1"}


def make_address(**changes: Any) -> Address:
    """Return the address of ``ADDRESS_WIRE`` with ``changes``."""
    values: dict[str, Any] = {"name1": "Erika Example", "street": "Sample Street 1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}
    return Address(**(values | changes))
