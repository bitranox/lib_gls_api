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

Other operations: `cancel_parcel(track_id)`, `reprint_parcel(identifier)` (cancels the old label
and makes a new one), `update_parcel_weight(identifier, weight=...)`,
`allowed_services(source, destination)` and `end_of_day(day)`.

`end_of_day` closes the day for every shipper your login can use and cannot be undone.

A parcel that has not been through the end of day can be reported as not found, so
`NotFoundError` is no proof that it was never created.
