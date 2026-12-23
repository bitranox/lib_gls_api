"""The rules that need a whole request; each returns what is wrong, and an empty tuple for nothing.

Rules about today's date, the country or the contract stay with GLS.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from ..domain.enums import LabelFormat, ServiceName, TemplateSet
from ..domain.errors import FieldProblem
from .services import NamedService, PickAndReturnService, PickAndShipService
from .shipments import ReturnLabels

if TYPE_CHECKING:
    from collections.abc import Iterator

    from .shipments import CustomContent, PrintingOptions, Shipment

__all__ = ["printing_problems", "reference_problems", "shipment_problems"]

_ROYAL_MAIL = "ROYALMAIL"
_LIGHTEST_TYRE = Decimal(3)
_WITH_CUSTOM_CONTENT = frozenset({LabelFormat.PDF, LabelFormat.PNG, LabelFormat.PNG_200})


def reference_problems(shipment: Shipment) -> tuple[FieldProblem, ...]:
    """Return a problem when nobody could look for the shipment after a lost answer."""
    if shipment.references or any(parcel.references for parcel in shipment.parcels):
        return ()
    return (FieldProblem(field="references", message="set one here or on a parcel, or nobody can look for a lost shipment"),)


def shipment_problems(shipment: Shipment) -> tuple[FieldProblem, ...]:
    """Return the services that do not fit the rest of the shipment."""
    return (*_named_problems(shipment), *_pickup_problems(shipment))


def _named_problems(shipment: Shipment) -> Iterator[FieldProblem]:
    names = {service.name for service in shipment.services if isinstance(service, NamedService)}
    if names & {ServiceName.T24, ServiceName.T48} and shipment.carrier != _ROYAL_MAIL:
        yield FieldProblem(field="carrier", message=f"must be {_ROYAL_MAIL} for the services T24 and T48")
    if ServiceName.TYRE in names:
        for index, parcel in enumerate(shipment.parcels):
            if parcel.weight <= _LIGHTEST_TYRE:
                yield FieldProblem(field=f"parcels.{index}.weight", message="must be above 3 kg for the service TYRE")


def _pickup_problems(shipment: Shipment) -> Iterator[FieldProblem]:
    if not any(isinstance(service, (PickAndShipService, PickAndReturnService)) for service in shipment.services):
        return
    address = shipment.consignee.address
    for name, value in (("contact_person", address.contact_person), ("phone", address.phone)):
        if value is None:
            yield FieldProblem(field=f"consignee.address.{name}", message="is needed where GLS picks a parcel up")
    ships = any(isinstance(service, PickAndShipService) for service in shipment.services)
    if ships and (shipment.shipper is None or shipment.shipper.alternative_address is None):
        yield FieldProblem(field="shipper.alternative_address", message="is needed for PickAndShip: it is where the parcel goes")


def printing_problems(printing: PrintingOptions, custom_content: CustomContent | None) -> tuple[FieldProblem, ...]:
    """Return the label outputs GLS cannot make."""
    if not isinstance(printing, ReturnLabels):
        return ()
    found = [
        FieldProblem(field=f"printing.outputs.{index}.template", message="must be ZPL_200 or ZPL_300 for the format ZEBRA")
        for index, output in enumerate(printing.outputs)
        if output.format == LabelFormat.ZEBRA and output.template == TemplateSet.NONE
    ]
    if custom_content is not None and not any(output.format in _WITH_CUSTOM_CONTENT for output in printing.outputs):
        found.append(FieldProblem(field="custom_content", message="needs an output in PDF, PNG or PNG_200"))
    return tuple(found)
