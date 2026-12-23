"""Short ways to the common shipments. Each returns a :class:`Shipment`; nothing is sent.

``reference`` becomes the shipment reference: it is what finds the shipment again when an
answer is lost, so every builder needs one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from .domain.errors import FieldProblem, RequestValueError
from .models._base import from_caller
from .models.addresses import Address, Consignee, Shipper
from .models.services import PickAndReturnService, PickAndShipService, ShopDeliveryService, ShopReturnService
from .models.shipments import Shipment

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import date

    from .domain.enums import ReturnQrFormat
    from .models._base import WeightInput
    from .models.services import ParcelService, ShipmentService

__all__ = ["parcel_shipment", "pickup_shipment", "shop_delivery_shipment", "shop_return_shipment"]

_T = TypeVar("_T")

#: What an error names: a shipment is built to be created.
_OPERATION = "create_shipment"


def parcel_shipment(
    to: Address | Consignee,
    *,
    weights: Sequence[WeightInput],
    reference: str,
    services: Sequence[ShipmentService] = (),
    parcel_services: Sequence[ParcelService] = (),
) -> Shipment:
    """Return a shipment with one parcel for each weight.

    Args:
        to: The receiver.
        weights: The weight of each parcel in kilograms.
        reference: Your own number for the shipment.
        services: Services of the whole shipment.
        parcel_services: Services that go onto every parcel.

    Returns:
        The shipment.

    Raises:
        RequestValueError: A value cannot be sent; ``problems`` names the field.

    Examples:
        >>> address = Address(name1="Erika Example", street="Sample Street 1", zip_code="1010", city="Vienna", country_code="AT")
        >>> parcel_shipment(address, weights=["2.5", 4], reference="ORDER-1").wire()["ShipmentUnit"]
        [{'Weight': '2.5'}, {'Weight': '4'}]
    """
    if isinstance(weights, str):
        # A text is a sequence too: "25" would become parcels of 2 kg and 5 kg.
        raise RequestValueError(_OPERATION, problems=[FieldProblem(field="weights", message="must be a list of weights, not one text")])
    values = {
        "consignee": Consignee(address=to) if isinstance(to, Address) else to,
        "parcels": tuple({"weight": weight, "services": tuple(parcel_services)} for weight in weights),
        "references": (reference,),
        "services": tuple(services),
    }
    return _built(lambda: Shipment.model_validate(values))


def shop_delivery_shipment(to: Address | Consignee, *, shop_id: str, weights: Sequence[WeightInput], reference: str) -> Shipment:
    """Return a shipment the receiver collects at a parcel shop.

    Args:
        to: The receiver.
        shop_id: The parcel shop.
        weights: The weight of each parcel in kilograms.
        reference: Your own number for the shipment.

    Returns:
        The shipment.

    Raises:
        RequestValueError: A value cannot be sent; ``problems`` names the field.
    """
    service = _built(lambda: ShopDeliveryService(shop_id=shop_id))
    return parcel_shipment(to, weights=weights, reference=reference, services=(service,))


def shop_return_shipment(sender: Address | Consignee, *, reference: str, weight: WeightInput, labels: int = 1, qr: ReturnQrFormat | None = None) -> Shipment:
    """Return the shipment for a return the sender hands in at a parcel shop.

    Args:
        sender: Who sends the goods back.
        reference: Your own number for the return.
        weight: The weight of the parcel in kilograms.
        labels: How many return labels.
        qr: Return a QR code of this format instead of a label.

    Returns:
        The shipment.

    Raises:
        RequestValueError: A value cannot be sent; ``problems`` names the field.
    """
    service = _built(lambda: ShopReturnService(labels=labels, qr=qr))
    return parcel_shipment(sender, weights=(weight,), reference=reference, services=(service,))


def pickup_shipment(
    pick_up_at: Address | Consignee,
    *,
    pickup_date: date,
    weights: Sequence[WeightInput],
    reference: str,
    deliver_to: Address | None = None,
) -> Shipment:
    """Return a shipment GLS picks up at an address.

    Without ``deliver_to`` the parcels come back to you (PickAndReturn); with it they go on to
    that address (PickAndShip). The address to pick up at needs a contact person and a phone.

    Args:
        pick_up_at: Where GLS collects the parcels.
        pickup_date: The day of the collection.
        weights: The weight of each parcel in kilograms.
        reference: Your own number for the shipment.
        deliver_to: Where the parcels go, when it is not to you.

    Returns:
        The shipment.

    Raises:
        RequestValueError: A value cannot be sent; ``problems`` names the field.
    """
    kind = PickAndReturnService if deliver_to is None else PickAndShipService
    service = _built(lambda: kind(pickup_date=pickup_date))
    shipment = parcel_shipment(pick_up_at, weights=weights, reference=reference, services=(service,))
    if deliver_to is None:
        return shipment
    return _built(lambda: Shipment.model_validate(dict(shipment) | {"shipper": Shipper(alternative_address=deliver_to)}))


def _built(build: Callable[[], _T]) -> _T:
    return from_caller(_OPERATION, build, name="shipment")
