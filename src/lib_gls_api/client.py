"""The client: one method for each operation of the ShipIT API.

A method checks what needs the whole request, sends it through the transport, and reads the
answer into a model. After a write whose answer cannot be read it raises
:class:`CompletedButUnreadableError`: GLS carried it out, so it must not be sent again.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date  # noqa: TC003 - part of the public signatures
from decimal import Decimal  # noqa: TC003 - part of the public signatures
from typing import TYPE_CHECKING, TypeVar

from pydantic import TypeAdapter

from .application import operations as api
from .application.handover import SendRecord
from .builders import parcel_shipment
from .cancellation import FailedCancellation, ShipmentCancellation, cancel_each
from .domain.errors import CompletedButUnreadableError, FieldProblem, RequestValueError, UnexpectedResponseError
from .domain.text import loggable, printable
from .models._base import (
    AnswerFormatError,
    AnswerModel,
    CountryCode,
    RequestDate,
    Text20,
    TrackId,
    Weight,
    from_caller,
    read_answer,
    to_json_bytes,
    wire_value,
)
from .models.addresses import Shipper
from .models.checks import printing_problems, reference_problems, shipment_problems
from .models.created import CreatedShipment
from .models.operations import AllowedServices, Cancellation, EndOfDayReport, ValidationReport, WeightUpdate
from .models.parcelshops import ParcelShop, ParcelShops
from .models.pickups import PickupConfirmation
from .models.services import ShopId
from .models.shipments import ReturnLabels, Shipment
from .models.tracking import ParcelDetails, ProofOfDelivery, TrackedParcels
from .shop_stream import ParcelShopStream

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from types import TracebackType
    from typing import Self

    from .application.ports import GlsTransport
    from .models._base import RequestModel, WeightInput
    from .models.addresses import Address, Consignee, Place
    from .models.operations import ParcelIdentifier
    from .models.parcelshops import AddressSearch, LocationSearch
    from .models.pickups import PickupOrder
    from .models.services import ShipmentService
    from .models.shipments import CustomContent, PrintingOptions, ReturnOptions
    from .models.tracking import TrackedParcel

__all__ = ["ClientDefaults", "GlsClient", "ParcelShopStream"]

_logger = logging.getLogger("lib_gls_api")

_T = TypeVar("_T")
_M = TypeVar("_M", bound=AnswerModel)

_DAY: TypeAdapter[date] = TypeAdapter(RequestDate)
_WEIGHT: TypeAdapter[Decimal] = TypeAdapter(Weight)
_COUNTRY: TypeAdapter[str] = TypeAdapter(CountryCode)
_TRACK_ID: TypeAdapter[str] = TypeAdapter(TrackId)
_CONTACT_ID: TypeAdapter[str] = TypeAdapter(Text20)
# The shop ID becomes part of the URL, so it holds nothing that could name another path.
_SHOP_ID: TypeAdapter[str] = TypeAdapter(ShopId)

# A shipment has at most 150 parcels, each with an exchange parcel: its line names every one.
_MOST_NAMED = 300
_ONE_MIB = 1024 * 1024
_MIDDLEWARE = "lib_gls_api"


@dataclass(frozen=True, slots=True)
class ClientDefaults:
    """What a client fills into a call that leaves it open.

    Attributes:
        contact_id: The shipper's contact ID at GLS.
        middleware: The name of the software, sent with each shipment.
        identifier: The name of the workplace, or None.
        printing: How the labels are made.
        max_shop_bytes: The most bytes one parcel shop of a country list may have.
    """

    contact_id: str | None = None
    middleware: str = _MIDDLEWARE
    identifier: str | None = None
    printing: PrintingOptions = field(default_factory=ReturnLabels.pdf)
    max_shop_bytes: int = _ONE_MIB

    def __post_init__(self) -> None:
        """Refuse a limit no shop fits; each other default is checked with the call that uses it."""
        if self.max_shop_bytes < 1:
            raise ValueError("max_shop_bytes must be at least 1")


class GlsClient:
    """The ShipIT API. One client may be used from several threads.

    Every method raises a subclass of :class:`GlsError`. For a write, ``error.outcome`` says
    whether GLS may have carried it out. Reading a list of parcel shops can also raise ``OSError``,
    when the temporary file cannot be written.
    """

    def __init__(self, transport: GlsTransport, *, defaults: ClientDefaults | None = None) -> None:
        """Create the client.

        Args:
            transport: Sends the requests.
            defaults: What a call leaves open.
        """
        self._transport = transport
        self._defaults = defaults or ClientDefaults()

    def close(self) -> None:
        """Release the connections."""
        self._transport.close()

    def __enter__(self) -> Self:
        """Return the client."""
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None) -> None:
        """Release the connections."""
        self.close()

    # --- shipments ---------------------------------------------------------------------------

    def ship(self, to: Address | Consignee, *, weights: Sequence[WeightInput], reference: str, services: Sequence[ShipmentService] = ()) -> CreatedShipment:
        """Create a shipment with one parcel for each weight: the common case in one call.

        A value that cannot be sent raises :class:`RequestValueError`, as in every other method.
        """
        return self.create_shipment(parcel_shipment(to, weights=weights, reference=reference, services=services))

    def create_shipment(
        self,
        shipment: Shipment,
        *,
        printing: PrintingOptions | None = None,
        custom_content: CustomContent | None = None,
        return_options: ReturnOptions | None = None,
    ) -> CreatedShipment:
        """Create the parcels and return their numbers and labels. Never sent twice."""
        filled = self._filled(api.CREATE_SHIPMENT, shipment)
        output = printing if printing is not None else self._defaults.printing
        _refuse(
            api.CREATE_SHIPMENT,
            (*_contact_problems(filled), *reference_problems(filled), *shipment_problems(filled), *printing_problems(output, custom_content)),
        )
        body = {"Shipment": filled.wire(), "PrintingOptions": output.wire()} | _extras(custom_content, return_options)
        references = (*filled.references, *(reference for parcel in filled.parcels for reference in parcel.references))
        request = api.OperationRequest(api.CREATE_SHIPMENT, body=to_json_bytes(body), references=references)
        return self._write(request, _reader(CreatedShipment, key="CreatedShipment"), track_ids=lambda found: found.all_track_ids)

    def validate_shipment(self, shipment: Shipment) -> ValidationReport:
        """Ask GLS what is wrong with a shipment, without creating it."""
        filled = self._filled(api.VALIDATE_SHIPMENT, shipment)
        _refuse(api.VALIDATE_SHIPMENT, (*_contact_problems(filled), *shipment_problems(filled)))
        request = api.OperationRequest(api.VALIDATE_SHIPMENT, body=to_json_bytes({"Shipment": filled.wire()}))
        return self._read(request, _reader(ValidationReport))

    def cancel_parcel(self, track_id: str) -> Cancellation:
        """Cancel one parcel."""
        return self._cancel(_checked(api.CANCEL_PARCEL, _TRACK_ID, track_id, name="track_id"), SendRecord())

    def cancel_shipment(self, shipment: CreatedShipment | Sequence[str]) -> ShipmentCancellation:
        """Cancel every parcel of a shipment.

        GLS cancels one parcel per request. A parcel that GLS refuses does not stop the others; a
        failure that would hit them all does, such as no access, a wrong path or no connection. The parcels not
        tried then are in ``failed`` too, with ``tried=False``. A TrackID given twice is sent once.

        Args:
            shipment: What :meth:`create_shipment` returned, exchange parcels included, or the TrackIDs.

        Returns:
            What became of each parcel; ``accepted`` is true only when all are cancelled or pending.

        Raises:
            RequestValueError: There is no TrackID, or one is not usable; nothing was sent.
        """
        if isinstance(shipment, CreatedShipment):
            return self._cancel_created(shipment.all_track_ids)
        given = shipment
        if isinstance(given, str) or not given:
            raise RequestValueError(api.CANCEL_PARCEL.name, problems=(FieldProblem(field="track_ids", message="must be a list of at least one TrackID"),))
        tracks = tuple(_checked(api.CANCEL_PARCEL, _TRACK_ID, track_id, name="track_id") for track_id in given)
        return cancel_each(tuple(dict.fromkeys(tracks)), self._cancel)

    def _cancel_created(self, named: Sequence[str]) -> ShipmentCancellation:
        """Cancel parcels GLS named; an ID it would not take back is reported and does not stop the others."""
        usable: list[str] = []
        unusable: list[FailedCancellation] = []
        for track_id in dict.fromkeys(named):
            try:
                usable.append(_checked(api.CANCEL_PARCEL, _TRACK_ID, track_id, name="track_id"))
            except RequestValueError as error:
                unusable.append(FailedCancellation(track_id, error, tried=False))
        done = cancel_each(usable, self._cancel)
        return ShipmentCancellation(parcels=done.parcels, failed=(*done.failed, *unusable))

    def _cancel(self, track_id: str, record: SendRecord) -> Cancellation:
        request = api.OperationRequest(api.CANCEL_PARCEL, path_values=(("track_id", track_id),), references=(track_id,))
        found = self._write(request, _reader(Cancellation), track_ids=lambda found: (found.track_id or track_id,), record=record)
        # Without it, the result of several parcels could not say which one it is about.
        return found if found.track_id else found.model_copy(update={"track_id": track_id})

    def allowed_services(self, source: Place, destination: Place, *, contact_id: str | None = None) -> AllowedServices:
        """Return the products and services a route could have; without a contact ID, the general ones."""
        body: dict[str, object] = {"Source": source.wire(), "Destination": destination.wire()}
        if contact_id is not None:
            body["ContactID"] = _checked(api.ALLOWED_SERVICES, _CONTACT_ID, contact_id, name="contact_id")
        return self._read(api.OperationRequest(api.ALLOWED_SERVICES, body=to_json_bytes(body)), _reader(AllowedServices))

    def end_of_day(self, day: date) -> EndOfDayReport:
        """Close the day for every shipper the user can access, and return what was closed."""
        closed = _checked(api.END_OF_DAY, _DAY, day, name="day").isoformat()
        request = api.OperationRequest(api.END_OF_DAY, query=(("date", closed),), references=(closed,))
        return self._write(
            request,
            _reader(EndOfDayReport),
            track_ids=lambda found: tuple(parcel.track_id for shipment in found.shipments for parcel in shipment.parcels if parcel.track_id),
        )

    def update_parcel_weight(self, parcel: ParcelIdentifier, *, weight: WeightInput) -> Decimal:
        """Set the weight of a parcel and return the weight GLS now holds.

        GLS ignores a change below 0.2 kg; the weight returned is then the old one.
        """
        checked = _checked(api.UPDATE_PARCEL_WEIGHT, _WEIGHT, weight, name="weight")
        body = parcel.wire() | {"Weight": wire_value(checked)}
        request = api.OperationRequest(api.UPDATE_PARCEL_WEIGHT, body=to_json_bytes(body), references=parcel.references)
        return self._write(request, _reader(WeightUpdate), track_ids=lambda _: ()).weight

    def reprint_parcel(
        self,
        parcel: ParcelIdentifier,
        *,
        created_on: date | None = None,
        printing: PrintingOptions | None = None,
        custom_content: CustomContent | None = None,
        return_options: ReturnOptions | None = None,
    ) -> CreatedShipment:
        """Cancel the label of a parcel and make a new one. It is a repair, not a check."""
        output = printing if printing is not None else self._defaults.printing
        _refuse(api.REPRINT_PARCEL, printing_problems(output, custom_content))
        body: dict[str, object] = dict(parcel.wire())
        if created_on is not None:
            body["CreationDate"] = _checked(api.REPRINT_PARCEL, _DAY, created_on, name="created_on").isoformat()
        body |= {"PrintingOptions": output.wire()} | _extras(custom_content, return_options)
        request = api.OperationRequest(api.REPRINT_PARCEL, body=to_json_bytes(body), references=parcel.references)
        return self._write(request, _reader(CreatedShipment, key="CreatedShipment"), track_ids=lambda found: found.all_track_ids)

    # --- tracking ----------------------------------------------------------------------------

    def find_parcels(self, *, date_from: date, date_to: date, parcel: ParcelIdentifier | None = None) -> tuple[TrackedParcel, ...]:
        """Return the parcels created from ``date_from`` to ``date_to``, both days included."""
        first = _checked(api.FIND_PARCELS, _DAY, date_from, name="date_from")
        last = _checked(api.FIND_PARCELS, _DAY, date_to, name="date_to")
        if first > last:
            _refuse(api.FIND_PARCELS, (FieldProblem(field="date_from", message="is after date_to"),))
        body = (parcel.wire() if parcel is not None else {}) | {"DateFrom": first.isoformat(), "DateTo": last.isoformat()}
        return self._read(api.OperationRequest(api.FIND_PARCELS, body=to_json_bytes(body)), _reader(TrackedParcels)).parcels

    def parcel_details(self, parcel: ParcelIdentifier) -> ParcelDetails:
        """Return everything GLS knows of one parcel, with its history."""
        return self._read(_about(api.PARCEL_DETAILS, parcel), _reader(ParcelDetails, key="UnitDetail"))

    def proof_of_delivery(self, parcel: ParcelIdentifier) -> ProofOfDelivery:
        """Return the proof of delivery of a delivered parcel."""
        return self._read(_about(api.PROOF_OF_DELIVERY, parcel), _reader(ProofOfDelivery, key="PODItem"))

    # --- parcel shops ------------------------------------------------------------------------

    def parcel_shop(self, shop_id: str) -> ParcelShop:
        """Return one parcel shop."""
        shop = _checked(api.PARCEL_SHOP, _SHOP_ID, shop_id, name="shop_id")
        return self._read(api.OperationRequest(api.PARCEL_SHOP, path_values=(("shop_id", shop),)), _reader(ParcelShop))

    def open_parcel_shops(self, country_code: str) -> ParcelShopStream:
        """Return the parcel shops of a country, to be read inside a ``with`` block."""
        country = _checked(api.OPEN_PARCEL_SHOPS, _COUNTRY, country_code, name="country_code")
        request = api.OperationRequest(api.OPEN_PARCEL_SHOPS, path_values=(("country_code", country),))
        return ParcelShopStream(self._transport, request, max_shop_bytes=self._defaults.max_shop_bytes)

    def parcel_shops_near_address(self, search: AddressSearch) -> tuple[ParcelShop, ...]:
        """Return the parcel shops near an address."""
        return self._shops(api.PARCEL_SHOPS_NEAR_ADDRESS, search)

    def parcel_shops_near_location(self, search: LocationSearch) -> tuple[ParcelShop, ...]:
        """Return the parcel shops near a point."""
        return self._shops(api.PARCEL_SHOPS_NEAR_LOCATION, search)

    # --- pickups -----------------------------------------------------------------------------

    def order_pickup(self, order: PickupOrder) -> PickupConfirmation:
        """Order a driver to collect parcels, and return the day GLS names. Never sent twice."""
        contact = order.contact_id or self._defaults.contact_id
        if contact is None:
            raise RequestValueError(api.ORDER_PICKUP.name, problems=(FieldProblem(field="contact_id", message="is not set"),))
        contact = _checked(api.ORDER_PICKUP, _CONTACT_ID, contact, name="contact_id")
        body = order.wire() | {"ContactID": contact}
        request = api.OperationRequest(api.ORDER_PICKUP, body=to_json_bytes(body), references=(contact, order.preferred_date.isoformat()))
        return self._write(request, _reader(PickupConfirmation), track_ids=lambda _: ())

    # --- inside ------------------------------------------------------------------------------

    def _filled(self, spec: api.OperationSpec, shipment: Shipment) -> Shipment:
        """Return the shipment with the defaults in the fields it leaves open."""
        return from_caller(spec.name, lambda: self._with_defaults(shipment), name="shipment")

    def _with_defaults(self, shipment: Shipment) -> Shipment:
        shipper = shipment.shipper or Shipper()
        if shipper.contact_id is None and self._defaults.contact_id is not None:
            shipper = Shipper.model_validate(dict(shipper) | {"contact_id": self._defaults.contact_id})
        changes = {
            "shipper": shipper,
            "identifier": shipment.identifier or self._defaults.identifier,
            "middleware": shipment.middleware or self._defaults.middleware,
        }
        return Shipment.model_validate(dict(shipment) | changes)

    def _shops(self, spec: api.OperationSpec, search: RequestModel) -> tuple[ParcelShop, ...]:
        return self._read(api.OperationRequest(spec, body=to_json_bytes(search.wire())), _reader(ParcelShops)).shops

    def _read(self, request: api.OperationRequest, read: Callable[[bytes], _T]) -> _T:
        answer = self._transport.call(request)
        try:
            return read(answer.body)
        except AnswerFormatError as error:
            problems = error.problems
        # Raised outside the handler: the cause would keep the values of the answer.
        raise UnexpectedResponseError(request.spec.name, problems=problems)

    def _write(
        self, request: api.OperationRequest, read: Callable[[bytes], _T], *, track_ids: Callable[[_T], Sequence[str]], record: SendRecord | None = None
    ) -> _T:
        answer = self._transport.call(request, record=record)
        name = request.spec.name
        try:
            found = read(answer.body)
        except AnswerFormatError as error:
            problems = error.problems
        else:
            _logger.info("%s: HTTP %d. TrackIDs: %s", name, answer.status, _named(track_ids(found)))
            return found
        _logger.warning(
            "%s: HTTP %d, but the answer cannot be read, outcome completed. References: %s",
            name,
            answer.status,
            printable(", ".join(request.references)) or "none given",
        )
        raise CompletedButUnreadableError(name, problems=problems, references=request.references, body=answer.body)


def _reader(kind: type[_M], *, key: str | None = None) -> Callable[[bytes], _M]:
    return lambda body: read_answer(kind, body, key=key)


def _about(spec: api.OperationSpec, parcel: ParcelIdentifier) -> api.OperationRequest:
    return api.OperationRequest(spec, body=to_json_bytes(parcel.wire()), references=parcel.references)


def _extras(custom_content: CustomContent | None, return_options: ReturnOptions | None) -> dict[str, object]:
    found: dict[str, object] = {}
    if custom_content is not None:
        found["CustomContent"] = custom_content.wire()
    if return_options is not None:
        found["ReturnOptions"] = return_options.wire()
    return found


def _contact_problems(shipment: Shipment) -> tuple[FieldProblem, ...]:
    if shipment.shipper is not None and shipment.shipper.contact_id is not None:
        return ()
    return (FieldProblem(field="shipper.contact_id", message="is not set"),)


def _refuse(spec: api.OperationSpec, problems: Sequence[FieldProblem]) -> None:
    if problems:
        raise RequestValueError(spec.name, problems=problems)


def _named(track_ids: Sequence[str]) -> str:
    """Return TrackIDs for a log line: a closed day can hold thousands, and its report names them all."""
    more = len(track_ids) - _MOST_NAMED
    return ", ".join(map(loggable, track_ids[:_MOST_NAMED])) + (f" and {more} more" if more > 0 else "") or "none"


def _checked(spec: api.OperationSpec, kind: TypeAdapter[_T], value: object, *, name: str) -> _T:
    return from_caller(spec.name, lambda: kind.validate_python(value), name=name)
