---
name: gls-shipping
description: Use when sending, labelling, cancelling or tracking a parcel with GLS, ordering a GLS pickup, or finding a GLS parcel shop, from Python or a shell script; when code or a task uses lib_gls_api, the lib-gls-api command or the GLS ShipIT REST API; or when a GLS shipment timed out, a GLS label is lost, or you print GLS labels yourself from the barcode and routing data.
---

# Shipping with GLS

`lib_gls_api` is a typed client and command line for the GLS ShipIT REST API.

## Rules

1. **`ship`, `create_shipment` and `order_pickup` are real orders** unless the configured address is a
   GLS test system. To try something out, use `health` and `validate_shipment`. Create a shipment only when
   the user asked for that parcel to be sent.
2. **Never repeat a call that ended with the outcome `unknown` or `completed`.** A second shipment is a
   second paid parcel, and a new reference does not change that. See "When a call fails".
3. **Give every shipment its own reference, never used for another one, and store it before the call.** It is the
   only way to find a shipment whose answer got lost. After `refused` or `not_sent` nothing was created, so send
   the corrected shipment with the same reference. Put no personal data into it: references are logged, and some
   errors print them, when a write fails.
4. **`end_of_day` closes the day for every shipper of the login and cannot be undone.** Run it only when
   the user asks for it.
5. `reprint_parcel` cancels the old label. `update_parcel_weight`, `cancel_*` and `order_pickup` change
   data too. Everything else only reads.

## Install and configure

It runs on Python 3.15 on Linux only: no other Python version, no Windows, no macOS. The package is not on PyPI;
install it from GitHub:

```bash
uv add "lib_gls_api @ git+https://github.com/bitranox/lib_gls_api"   # into a project
uv tool install git+https://github.com/bitranox/lib_gls_api            # the command alone
```

The library is tested against a fake GLS server and has not run against a GLS system. Tell the user so before
the first real shipment, and try a GLS test system first when they have one.

GLS gives you the address, the login and the contact ID. Put them into a configuration file. For one user that is
`~/.config/lib_gls_api/config.toml`, for a service or the whole machine `/etc/lib_gls_api/config.toml`.

```toml
[gls]
base_url = "https://shipit.example"      # scheme and host only
path_prefix = "/backend/rs"
auth = "oauth2"                          # or "basic" with username and password_file
client_id = "my-client"
client_secret_file = "/etc/lib_gls_api/client_secret"   # absolute path; the secret; one line ending is fine
token_url = "https://login.example/oauth2/token"
contact_id = "0400000000"

[gls.labels]
format = "PDF"                           # used when a call names no format
```

- Make the secret file readable for the service's user only (`chmod 600`, owner that user).
- Environment variables win over files: `LIB_GLS_API___GLS__CONTACT_ID=...`,
  `LIB_GLS_API___GLS__HTTP__MAX_RETRIES=...`.
- **A `.env` file may set the address (`base_url`, `path_prefix`, `token_url`) or `ca_file` only when it also holds the
  secret itself** (`GLS__CLIENT_SECRET=...` or `GLS__PASSWORD=...`). A `.env` with the address and no secret, or with the
  address and only `client_secret_file` or `password_file`, is refused with a `ConfigurationError`. For a service,
  use the configuration file above.
- `lib-gls-api health` proves the address and the login, not that the contact ID may ship. In code,
  `load_settings().missing()` lists what a client cannot be built without; it does not report a missing `contact_id`.

## Ship and get labels

The later examples use the imports and `to` of this one.

```python
from lib_gls_api import Address, ReturnLabels, create_client, load_settings, parcel_shipment, save_labels

to = Address(name1="Erika Example", street="Sample Street", street_number="1", zip_code="1010", city="Vienna", country_code="AT")

with create_client(load_settings()) as gls:
    shipment = parcel_shipment(to, weights=["2.5", "1"], reference="ORDER-1")  # kg, one weight per parcel
    report = gls.validate_shipment(shipment)  # creates nothing
    if not report.valid or report.issues:
        raise SystemExit([(issue.rule, issue.location) for issue in report.issues])
    created = gls.create_shipment(shipment, printing=ReturnLabels.zpl(dpi=300))  # REAL shipment
    paths = save_labels(created, "out", stem="ORDER-1")  # out/ORDER-1-1.zpl, ...: one for each file GLS sent
    print(created.track_ids, paths)
```

- `printing` is optional; without it, and in the short form, the label format of the settings applies: `gls.ship(to, weights=["2.5"], reference="ORDER-1")`.
- Formats: `ReturnLabels.pdf()`, `.png()`, `.png_200()`, `.zpl(dpi=200)`, `.zpl(dpi=300)`, `.qr()`. There is no
  other: for a Datamax or other printer, print the PNG or draw the label yourself (below).
- `save_labels` makes the folder and never replaces a file unless `overwrite=True`. When it fails (disk full), it raises an
  `OSError`, not a `GlsError`, and leaves none of the files (with `overwrite=True` those already written stay). `created` still holds the labels: call it again with
  another folder. Reprint only when the program has ended and `created` is lost. Never ship again.
- `created.documents` are the files (`.data` bytes, `.format`). `created.model_dump_json()` keeps the whole answer,
  labels included; `CreatedShipment.model_validate_json(text)` reads it back.
- **Compare only `len(created.parcels)` with the parcels you asked for**; look up a missing parcel by your reference. The
  number of files says nothing about the parcels: one file may hold several labels, two formats give two files, and a
  pickup shipment, `NamedPrinters`, `DefaultPrinters` and `ReturnOptions(print_data=False)` give none.
  `created.unreadable_documents` counts files that could not be read.
- **A reprint cancels the label in use.** Look at the saved files first, and reprint only a parcel that has no label.
  Nothing in the answer says which parcel a file belongs to: open the files and compare the printed labels with
  `created.track_ids`. If that does not settle it, a person decides; do not reprint on a guess.

A label that is lost, by TrackID and the day the parcel was created:

```python
from datetime import date

from lib_gls_api import ParcelIdentifier

with create_client(load_settings()) as gls:
    again = gls.reprint_parcel(ParcelIdentifier(track_id="ABCD1234"), created_on=date(2027, 1, 4), printing=ReturnLabels.zpl(dpi=300))
    save_labels(again, "out", stem="ORDER-1-again")
    print(again.track_ids)  # keep these: they can differ, and the old label is cancelled
```

## Print the label yourself

```python
with create_client(load_settings()) as gls:
    created = gls.ship(to, weights=["2.5"], reference="ORDER-2")
    for parcel in created.parcels:
        codes, route = parcel.barcodes, parcel.routing
        print(parcel.track_id, parcel.parcel_number)
        print(codes.primary_2d, codes.secondary_2d)  # contents of the two 2D codes
        print(codes.primary_1d if codes.print_primary_1d else None)  # 1D code, only when GLS says to print it
        print(route.final_location_code, route.tour, route.inbound_sorting_flag, route.hub_location)
```

Each value can be `None`; `parcel.barcodes` and `parcel.routing` themselves never are. `parcel.express`, `.services`, `.partner_data` and `.handling_text` hold what special
parcels need. `created.gdpr_lines` is the data protection text that belongs on the label. For the return services
(`ShopReturnService`, `PickAndShipService`, `PickAndReturnService`) print the consignee of the request as the sender.
The values are only the contents: this library does not say which symbology, size or layout GLS wants.
Get GLS's label specification before you print one of your own.

## Services

```python
from decimal import Decimal

from lib_gls_api import AddonLiabilityService, CashService, NamedService, ServiceName, shop_delivery_shipment

cash = CashService(amount=Decimal("49.90"), currency="EUR", reason="Order 3")
liability = AddonLiabilityService(amount=Decimal("1000"), currency="EUR", content="Spare parts")
with_cash = parcel_shipment(
    to,
    weights=["2"],
    reference="ORDER-3",
    parcel_services=[cash, liability],  # booked for EACH parcel
    services=[NamedService(name=ServiceName.FLEX_DELIVERY)],  # for the whole shipment
)
to_a_shop = shop_delivery_shipment(to, shop_id="040-1", weights=["2"], reference="ORDER-4")  # to = the recipient
```

- `CashService` is cash on delivery and needs a `reason`. `AddonLiabilityService` is the insurance of a parcel (a
  higher liability); `content` is optional.
- Parcel services: `CashService`, `AddonLiabilityService`, `HazardousGoodsService`, `LimitedQuantitiesService`,
  `ExWorksService`. All others belong to the shipment.
- A service without fields is a `NamedService(name=ServiceName...)`: `SIGNATURE`, `SATURDAY`, `BY_1200`, ...
  One with a class of its own is refused there.
- `allowed_services(Place(country_code="AT", zip_code="1010"), Place(country_code="DE", zip_code="80331"))` lists
  what a route offers; the contract decides what you may book.
- Also: `shop_return_shipment`, `pickup_shipment` (GLS collects elsewhere; that address needs `contact_person` and
  `phone`), and `Shipment(...)` for everything else.

## When a call fails

Every failed call to GLS raises a `GlsError`. After a call that changes something, `error.outcome` decides. After a read
it is `None`, or `not_sent` when the library itself refused a value or the configuration:

| `outcome`   | Meaning                                    | Next step                                                                                              |
|-------------|--------------------------------------------|--------------------------------------------------------------------------------------------------------|
| `not_sent`  | GLS never got it                           | fix the cause, then send it again                                                                      |
| `refused`   | GLS said no, nothing was done              | correct what the message names (request, login, address), or wait when GLS is busy; then send it again |
| `unknown`   | it may or may not exist (a timeout)        | do not repeat; look it up. Found: reprint. Not found: a person decides                                 |
| `completed` | it was done, but the answer cannot be used | do not repeat; look it up, reprint a parcel that has no label                                          |

```python
from datetime import date

from lib_gls_api import GlsError, Outcome, ParcelIdentifier

today = date.today()
with create_client(load_settings()) as gls:
    try:
        created = gls.create_shipment(parcel_shipment(to, weights=["2.5", "1"], reference="ORDER-5"))
    except GlsError as error:
        if error.outcome not in (Outcome.UNKNOWN, Outcome.COMPLETED):
            raise  # nothing was created: safe to correct and send again (in a batch: note it and go on)
        try:
            found = gls.find_parcels(date_from=today, date_to=today, parcel=ParcelIdentifier(shipment_reference="ORDER-5"))
        except GlsError:  # NotFoundError included
            found = ()
        # found: the shipment exists; reprint each parcel by its track_id.
        # fewer than you ordered: reprint those you have no label of, and treat the rest as not found.
        # not found: proves NOTHING. Park ORDER-5 for a person and go on with the next order.
        print("ORDER-5 needs a check", [parcel.track_id for parcel in found])
```

**Finding nothing is no permission to send again.** GLS can show a parcel only after its end of day or some days later.
Search again later; before creating the shipment anew, have the user ask GLS. A pickup cannot be looked up at all: after
`unknown` from `order_pickup`, ask GLS.

A request ends after 60 seconds (`[gls.http] request_timeout`). The library already retries reads and connections
that could not be made; never send a write again by a loop, only once its cause is fixed. A value GLS cannot take
raises `RequestValueError`; a wrong model such as `Address(...)` raises pydantic's `ValidationError`. `str(error)`
is safe to log as long as your references hold no personal data; `error.gls_message` is GLS's own text and can hold names and addresses, so do not log it.

## Cancel

```python
with create_client(load_settings()) as gls:
    done = gls.cancel_shipment(["ABCD1234", "ABCD1235"])  # or the CreatedShipment
    for item in done.parcels:
        print(item.track_id, item.result)  # CANCELLED, CANCELLATION_PENDING, or SCANNED
    for item in done.failed:
        print(item.track_id, item.error.outcome, item.tried)
    print("all cancelled:", done.accepted)
```

GLS cancels parcel by parcel. `SCANNED` (`CancellationResult.SCANNED`, which equals the text) means too late: GLS already has the parcel. The others are
cancelled all the same, but `done.accepted` is then false. `CANCELLATION_PENDING` counts as accepted; GLS finishes it. Never repeat a cancellation with the outcome
`unknown` before looking at the parcel.

## Track, parcel shops, pickup

```python
from datetime import date

from lib_gls_api import AddressSearch, ParcelIdentifier, PickupOrder

with create_client(load_settings()) as gls:
    for event in gls.parcel_details(ParcelIdentifier(track_id="ABCD1234")).history:
        print(event.at, event.location, event.description)

    shops = gls.parcel_shops_near_address(AddressSearch(country_code="AT", zip_code="1010", city="Vienna"))
    nearest = min(shops, key=lambda shop: float("inf") if shop.distance_km is None else shop.distance_km, default=None)

    with gls.open_parcel_shops("AT") as every_shop:  # one at a time, for little memory
        for shop in every_shop:
            print(shop.shop_id, shop.address.name1, shop.address.city)

    confirmed = gls.order_pickup(PickupOrder(preferred_date=date(2027, 1, 4), parcels=3))  # REAL order
    print(confirmed.pickup_date)  # GLS may name another day
```

`proof_of_delivery(identifier)` with `save_document(proof, "proof.pdf")` saves the signature. Read the list of a
country only inside its `with` block. `NotFoundError` from tracking does not prove that a parcel was never created.

## Command line

`order.json`; money, weights and dates are texts:

```json
{
  "shipment": {
    "consignee": {"address": {"name1": "Erika Example", "street": "Sample Street", "street_number": "1", "zip_code": "1010", "city": "Vienna", "country_code": "AT"}},
    "parcels": [{"weight": "2.5"}, {"weight": "1"}],
    "references": ["ORDER-6"]
  },
  "printing": {"kind": "return_labels", "outputs": [{"format": "ZEBRA", "template": "ZPL_300"}]}
}
```

```bash
answer=$(lib-gls-api ship order.json --out out --stem ORDER-6 --json)   # REAL shipment
rc=$?
if [ "$rc" -eq 0 ]; then
    printf '%s\n' "$answer" | jq -r '.data.parcels[].track_id'
else
    # A usage error has no outcome: nothing was sent.
    outcome=$(printf '%s\n' "$answer" | jq -r 'if .error.type == "UsageError" then "not_sent" else .error.outcome // empty end')
    case "$outcome" in
        not_sent)  echo "not sent: fix the cause and run it again" >&2; printf '%s\n' "$answer" | jq -r '.error.message' >&2 ;;
        refused)   echo "refused, nothing was created: correct what the message names, or wait when GLS is busy" >&2
                   printf '%s\n' "$answer" | jq -r '.error.message, .error.field // empty' >&2 ;;
        completed) echo "the parcels EXIST: do not ship again; do what the message says" >&2; printf '%s\n' "$answer" | jq '.data, .error' >&2 ;;
        *)         echo "it may exist (rc $rc): do not repeat, look up ORDER-6" >&2 ;;
    esac
    exit "$rc"
fi
```

- Exit codes: 0 done or yes; 1 the answer is no; 2 an error; 130 Ctrl-C, without JSON. `ship` never ends with 1. The
  answer is no when `validate` finds the shipment not valid or lists an issue, a parcel is not cancelled, a parcel or
  shop is not found, a list is empty, there is no proof of delivery yet, or `update-weight` finds another weight at GLS
  than the one given (GLS ignores a change below 0.2 kg). When GLS answers a shop search or `allowed-services` with an
  error instead of an empty list, that is 2.
- `--json` prints `ok`, `command`, `data`, `skipped`, and `error` when it failed. `data.files` names the saved files.
- With exit 0, read stderr too, and never ship again because of what it says: the shipment exists. `ship` warns there when
  GLS named fewer parcels than asked for, when a label file cannot be read, and when no file came although one was due.
  Look for the parcel it did not name with `track --shipment-reference`, from the day of the shipment on. Reprint that
  parcel when it is there; when it is not, a person decides. Leave the parcels whose labels you have alone.
  It does not notice a smaller number of files. With `--overwrite`, `ship` and `reprint` also warn when files of an
  earlier run are still in the folder: print only the files in `data.files`, never those.
- `track --shipment-reference REF --from DAY --to DAY --json` gives a list, `.data[].track_id`; `[]` with exit 1 means
  nothing found, which is no permission to ship again.
- Label choices: `PDF`, `PNG`, `PNG_200`, or `ZEBRA` with the template `ZPL_200` or `ZPL_300`.
- A file that could not be saved gives exit 2 and `completed`; the others are kept. Do what the message says: look at the
  saved files (`data.files`) first, and reprint only a parcel that has no label.

```text
lib-gls-api validate order.json
lib-gls-api reprint --track-id ABCD1234 --created-on 2027-01-04 --out out --format ZEBRA --template ZPL_300
lib-gls-api cancel ABCD1234 ABCD1235
lib-gls-api track --track-id ABCD1234
lib-gls-api track --shipment-reference ORDER-6 --from 2027-01-04 --to 2027-01-05   # look up a lost shipment
lib-gls-api pod --track-id ABCD1234 --out proof.pdf
lib-gls-api parcelshops address --country AT --zip 1010
lib-gls-api parcelshops country AT --out shops.jsonl
lib-gls-api allowed-services --from AT:1010 --to DE:80331
lib-gls-api pickup --date 2027-01-04 --parcels 3  # REAL order
```

`lib-gls-api COMMAND --help` lists every option, and `help(lib_gls_api.GlsClient)` every method.
