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
warehouse = Address(
    name1="Example Warehouse",
    street="Depot Street",
    zip_code="4020",
    city="Linz",
    country_code="AT",
    contact_person="Erika Example",
    phone="+43 1 000",
)
collected = pickup_shipment(warehouse, pickup_date=date(2027, 1, 5), weights=["2"], reference="PICKUP-1")
cash = CashService(amount="49.90", currency="EUR", reason="Order 3")
```

The address `pickup_shipment` collects at needs `contact_person` and `phone`; without them
`create_shipment` and `validate_shipment` refuse the shipment before anything is sent.

Services of the whole shipment go in `services=`, services of each parcel (cash on delivery,
liability, hazardous goods, limited quantities, ex works) in `parcel_services=`. For everything
else build a `Shipment` yourself; every field of the API is a typed field of it.

## Fixed values

Every value GLS fixes is an enum member. A text with the same value works too, and where GLS may
add values, a text the library does not know is sent, or returned, as it is.

| Product           | For                             |
|-------------------|---------------------------------|
| `Product.PARCEL`  | parcels; the default            |
| `Product.EXPRESS` | express parcels                 |
| `Product.FREIGHT` | freight; not for a pickup order |

A service with fields of its own has a class. The others are booked by name:
`NamedService(name=ServiceName.FLEX_DELIVERY)`. `ServiceName` also has a member for each class,
such as `ServiceName.CASH`: answers name the services that way.

| Service                                                                               | For                                                     |
|---------------------------------------------------------------------------------------|---------------------------------------------------------|
| `CashService`                                                                         | cash on delivery; a parcel service                      |
| `AddonLiabilityService`                                                               | a higher liability; a parcel service                    |
| `HazardousGoodsService`                                                               | dangerous goods; a parcel service                       |
| `LimitedQuantitiesService`                                                            | dangerous goods in limited quantities; a parcel service |
| `ExWorksService`                                                                      | the recipient pays; a parcel service                    |
| `ShopDeliveryService`                                                                 | delivery to a parcel shop                               |
| `ShopReturnService`                                                                   | a return handed in at a parcel shop                     |
| `IntercompanyService`                                                                 | return labels to another address                        |
| `ExchangeService`                                                                     | the driver delivers one parcel and takes another        |
| `DeliveryAtWorkService`                                                               | delivery to a person at a workplace                     |
| `DepositService`                                                                      | the driver leaves the parcel at a place                 |
| `IdentPinService`                                                                     | the recipient proves a PIN                              |
| `IdentService`                                                                        | the driver checks an identity document                  |
| `PickAndShipService`                                                                  | GLS collects at one address and delivers to another     |
| `PickAndReturnService`                                                                | GLS collects at an address and brings the parcel to you |
| `ServiceName.FLEX_DELIVERY`                                                           | the recipient can redirect the delivery                 |
| `ServiceName.PRIVATE_DELIVERY`                                                        | delivery to a private address                           |
| `ServiceName.SIGNATURE`                                                               | a signature is required                                 |
| `ServiceName.ADDRESSEE_ONLY`                                                          | only the addressee may accept                           |
| `ServiceName.GUARANTEED_24`                                                           | delivery within 24 hours                                |
| `ServiceName.COMPLETE_DELIVERY`                                                       | all parcels of the shipment together                    |
| `ServiceName.DOCUMENT_RETURN`                                                         | signed documents come back                              |
| `ServiceName.INBOUND`                                                                 | a third party pays                                      |
| `ServiceName.PHARMA`                                                                  | pharmaceuticals without cooling                         |
| `ServiceName.TYRE`                                                                    | tyres; each parcel above 3 kg                           |
| `ServiceName.T24`, `ServiceName.T48`                                                  | Royal Mail; `carrier=Carrier.ROYAL_MAIL` is needed      |
| `ServiceName.BY_0800`, `ServiceName.BY_0900`, `ServiceName.BY_1000`                   | delivery by that hour                                   |
| `ServiceName.BY_1200`, `ServiceName.BY_1300`                                          | delivery by that hour                                   |
| `ServiceName.SATURDAY_0900`, `ServiceName.SATURDAY_1000`, `ServiceName.SATURDAY_1200` | Saturday delivery by that hour                          |
| `ServiceName.SATURDAY`                                                                | Saturday delivery                                       |

| Label format          | Result                                        |
|-----------------------|-----------------------------------------------|
| `LabelFormat.PDF`     | PDF                                           |
| `LabelFormat.PNG`     | PNG                                           |
| `LabelFormat.PNG_200` | PNG for 200 dpi                               |
| `LabelFormat.ZEBRA`   | ZPL; needs `TemplateSet.ZPL_200` or `ZPL_300` |
| `LabelFormat.QR`      | a QR code as PNG                              |

`incoterm=` of a `Shipment` is needed when a parcel crosses a customs border. Which codes apply
depends on the destination:

| Incoterm                   | Code | Meaning                                  |
|----------------------------|------|------------------------------------------|
| `Incoterm.DDP`             | 10   | DDP: duties and taxes paid               |
| `Incoterm.DDP_VAT_PREPAID` | 18   | DDP, VAT collected in advance            |
| `Incoterm.DAP`             | 20   | DAP: the recipient pays duties and taxes |
| `Incoterm.DDP_VAT_UNPAID`  | 30   | DDP, VAT unpaid                          |
| `Incoterm.DAP_CLEARED`     | 40   | DAP, cleared                             |
| `Incoterm.DDP_SIMPLIFIED`  | 50   | DDP, simplified: low value, documents    |
| `Incoterm.PICK_AND_SHIP`   | 60   | only for PickAndShip and PickAndReturn   |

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

| Choice                                                   | Result                                                   |
|----------------------------------------------------------|----------------------------------------------------------|
| `ReturnLabels.pdf()`                                     | PDF                                                      |
| `ReturnLabels.png()`, `ReturnLabels.png_200()`           | PNG; the second for a 200 dpi printer                    |
| `ReturnLabels.zpl(dpi=200)`, `ReturnLabels.zpl(dpi=300)` | ZPL for a printer of that resolution                     |
| `ReturnLabels.qr()`                                      | a QR code instead of a label; only in some countries     |
| two of them, such as `ReturnLabels.pdf() + ...`          | both formats                                             |
| `NamedPrinters(...)`, `DefaultPrinters()`                | a local GLS installation prints them; no file comes back |

`created.documents` holds the files as bytes (`data`), `save_labels` writes them and never
replaces a file unless `overwrite=True`. To print labels of your own, each
`created.parcels[n]` carries `track_id`, `parcel_number`, `barcodes` (1D and 2D contents),
`routing` (tour, sorting flag, location codes) and the express data. GLS has no Datamax DPL
format; print the PNG there, or draw the label from this data.

A created shipment always names at least one parcel. An entry of GLS's answer that cannot be read
is left out, so it does not cost you the rest: `created.unreadable_documents` counts the files,
`created.unreadable_parcels` the parcels.

To see whether a parcel is missing, compare `len(created.parcels)` with the parcels you asked for.
The number of files says nothing about it: one file may hold several labels, and two formats give
two files. No file at all comes back for a pickup shipment (`PickAndShipService`,
`PickAndReturnService`), from `NamedPrinters` and `DefaultPrinters`, and with
`ReturnOptions(print_data=False)`.

`reprint_parcel` makes a new label and cancels the one in use. Look at the saved files first, and
reprint only a parcel that has no label; nothing in the answer says which parcel a file belongs to.
What the command line checks for you is in [cli.md](cli.md#for-scripts).

To keep an answer, store `created.model_dump_json()` and read it with
`CreatedShipment.model_validate_json(text)`. The files in it are ordinary base64.

`custom_content=CustomContent(...)` adds a logo or your own barcode to GLS's label.
