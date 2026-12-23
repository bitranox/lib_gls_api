# Tracking, parcel shops, pickups

```python
from datetime import date

from lib_gls_api import LocationSearch, ParcelIdentifier, PickupOrder, create_client, load_settings, save_document

with create_client(load_settings()) as gls:
    today = date.today()
    parcels = gls.find_parcels(date_from=today, date_to=today)  # by creation day
    one = ParcelIdentifier(track_id="ABCD1234")
    details = gls.parcel_details(one)  # status history
    proof = gls.proof_of_delivery(one)
    save_document(proof, "proof.pdf")

    shops = gls.parcel_shops_near_location(LocationSearch(latitude=48.2104, longitude=16.3567))
    shop = gls.parcel_shop(shops[0].shop_id)

    with gls.open_parcel_shops("AT") as every_shop:  # read one at a time
        count = sum(1 for _ in every_shop)

    gls.order_pickup(PickupOrder(preferred_date=date(2027, 1, 5), parcels=2))
```

Other operations: `reprint_parcel(identifier)` (cancels the old label
and makes a new one), `update_parcel_weight(identifier, weight=...)` (returns the weight GLS holds
afterwards; GLS ignores a change below 0.2 kg), `allowed_services(source, destination)` and `end_of_day(day)`.

A moment such as `TrackingEvent.at` or `delivered_at` has a UTC offset only when GLS sent one. Python
refuses to compare one that has it with one that has not, so check `at.tzinfo` before you sort.

## Cancelling

GLS cancels one parcel per request and documents no way to cancel a shipment as a whole.
`cancel_parcel(track_id)` cancels one; `cancel_shipment` cancels every parcel of what
`create_shipment` returned (or of a list of TrackIDs):

```python
from lib_gls_api import create_client, load_settings

with create_client(load_settings()) as gls:
    done = gls.cancel_shipment(["ABCD1234"])
    if not done.accepted:
        print(done.parcels, done.failed)  # already scanned, or a request that failed
```

A parcel GLS refuses does not stop the others. A failure that would hit them all does: no access, a
wrong `base_url` or `path_prefix`, GLS too busy or in maintenance, no connection, or no answer in
time. The parcels not tried are in
`done.failed` with `tried=False` and the outcome `not_sent`. Given what `create_shipment`
returned, `cancel_shipment` also cancels the second parcel of an exchange (`exchange_track_id`);
in a list of TrackIDs, name it yourself. If Ctrl-C ends the call, one log line says which parcels
are cancelled, not cancelled, not known and never sent.

A result `CANCELLATION_PENDING` means GLS will try again itself; `SCANNED` means it is too
late. Do not repeat a cancellation whose outcome is unknown without looking first: GLS answers a
second one with a server error.

`end_of_day` closes the day for every shipper your login can use and cannot be undone.

A parcel that has not been through the end of day can be reported as not found, so
`NotFoundError` is no proof that it was never created.
