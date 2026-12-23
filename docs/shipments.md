# Shipments and labels

## The short way

```python
from lib_gls_api import Address, create_client, load_settings, save_labels

to = Address(name1="Erika Example", street="Sample Street", street_number="1", zip_code="1010", city="Vienna", country_code="AT")

with create_client(load_settings()) as gls:
    created = gls.ship(to, weights=["2.5", "1"], reference="ORDER-1")  # one weight per parcel
    paths = save_labels(created, "labels")
```

Weights are kilograms as `Decimal`, `int`, `str` or `float`, with at most two decimals; a float
is read through its shortest text form, so `2.55` stays `2.55`. The contact ID comes from the
settings, and without a shipper address GLS uses the one it has for that ID.

## Builders

Each builder returns a `Shipment` for `create_shipment` or `validate_shipment`:

| Builder                  | For                                           |
|--------------------------|-----------------------------------------------|
| `parcel_shipment`        | parcels to an address, with optional services |
| `shop_delivery_shipment` | delivery to a parcel shop                     |
| `shop_return_shipment`   | a return handed in at a parcel shop           |
| `pickup_shipment`        | GLS collects the parcels somewhere else       |

```python
from datetime import date

from lib_gls_api import Address, CashService, pickup_shipment, shop_delivery_shipment, shop_return_shipment

to = Address(name1="Erika Example", street="Sample Street", zip_code="1010", city="Vienna", country_code="AT")

in_a_shop = shop_delivery_shipment(to, shop_id="040-1", weights=["2"], reference="ORDER-2")
a_return = shop_return_shipment(to, reference="RETURN-1", weight="2")
collected = pickup_shipment(to, pickup_date=date(2027, 1, 5), weights=["2"], reference="PICKUP-1")
cash = CashService(amount="49.90", currency="EUR", reason="Order 3")
```

Services of the whole shipment go in `services=`, services of each parcel (cash on delivery,
liability, hazardous goods, limited quantities, ex works) in `parcel_services=`. For everything
else build a `Shipment` yourself; every field of the API is a typed field of it.

## Check without creating

```python
from lib_gls_api import Address, create_client, load_settings, parcel_shipment

to = Address(name1="Erika Example", street="Sample Street", zip_code="1010", city="Vienna", country_code="AT")

with create_client(load_settings()) as gls:
    report = gls.validate_shipment(parcel_shipment(to, weights=["2"], reference="ORDER-3"))
    for issue in report.issues:
        print(issue.rule, issue.location)
```

## Labels

`printing=` of `create_shipment` chooses what comes back; without it the settings' `[gls.labels]`
format applies.

| Choice                                         | Result                         |
|------------------------------------------------|--------------------------------|
| `ReturnLabels.pdf()`                           | one PDF label per parcel       |
| `ReturnLabels.png()`                           | PNG                            |
| `ReturnLabels.of("ZEBRA", template="ZPL_200")` | ZPL for a 200 dpi printer      |
| `NamedPrinters(...)`, `DefaultPrinters()`      | GLS prints at its own printers |

`created.documents` holds the files as bytes (`data`), `save_labels` writes them and never
replaces a file unless `overwrite=True`. To print labels of your own, each
`created.parcels[n]` carries `track_id`, `parcel_number`, `barcodes` (1D and 2D contents),
`routing` (tour, sorting flag, location codes) and the express data. GLS has no Datamax DPL
format; print the PNG there, or draw the label from this data.

A created shipment always names at least one parcel. An entry of GLS's answer that cannot be read
is left out, so it does not cost you the rest: `created.unreadable_documents` counts the files,
`created.unreadable_parcels` the parcels. For a file that is missing, `reprint_parcel` makes a new
label. Compare `len(created.parcels)` with the parcels you asked for; `ship` on the command line
does, and warns on stderr.

To keep an answer, store `created.model_dump_json()` and read it with
`CreatedShipment.model_validate_json(text)`. The files in it are ordinary base64.

`custom_content=CustomContent(...)` adds a logo or your own barcode to GLS's label.
