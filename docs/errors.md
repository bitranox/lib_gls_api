# Errors and outcomes

Every failed call to GLS raises a `GlsError`. Two errors are not one: `save_labels` and
`save_document` raise an `OSError` when a file cannot be written, and a model you build yourself
raises pydantic's `ValidationError`. After a call that creates or changes something, `error.outcome`
says what is known:

| `outcome`   | Meaning                                    | What to do                                                                                                                          |
|-------------|--------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------|
| `not_sent`  | GLS never got the request                  | fix the cause, then send it again                                                                                                   |
| `refused`   | GLS said no; nothing was done              | correct what the message names: the request, the login or the address; when GLS is busy or in maintenance, wait. Then send it again |
| `unknown`   | it may or may not have been carried out    | **do not repeat it**; see below                                                                                                     |
| `completed` | it was carried out, the answer is unusable | do not repeat it                                                                                                                    |

`OutcomeUnknownError` and `CompletedButUnreadableError` carry `references`, your own references of
the request, to search for at GLS. When a call that changes something fails, the references are
written to the log, and some messages repeat them: put no personal data into a reference.

## After an unknown outcome

A second shipment is a second paid parcel, so find out first what became of the first one:

1. Give every shipment a reference of its own, never used for another one, and store it **before**
   the call. Only then does a parcel found under this reference prove that the shipment was created.
   After `refused` or `not_sent` nothing was created, so the corrected shipment keeps its reference.
2. Search for the reference, with `find_parcels` or `parcel_details`. An `AmbiguousParcelError` from
   `parcel_details` means that several parcels have it: the shipment **exists**.
3. **Finding nothing proves nothing.** GLS may report a parcel only after its end of day, or a few
   days later. The same holds for a `NotFoundError`.
4. When in doubt, ask GLS before you create the shipment again.

For a parcel that was made but whose label is lost, `reprint_parcel` makes a new label. It also
cancels the old one. Name the parcel by its TrackID; if you only have your reference, it must be
one you never used for another parcel, and give `created_on` too, or the label of an older parcel
can be cancelled.

```python
from lib_gls_api import Address, GlsError, Outcome, create_client, load_settings

to = Address(name1="Erika Example", street="Sample Street", zip_code="1010", city="Vienna", country_code="AT")

with create_client(load_settings()) as gls:
    try:
        gls.ship(to, weights=["2"], reference="ORDER-4")
    except GlsError as error:
        if error.outcome is Outcome.UNKNOWN:
            ...  # keep ORDER-4 for a person to check; finding nothing does not mean it is safe to repeat
        raise
```

A value GLS cannot take, such as a weight of 0.05 kg, is a `RequestValueError` from the client and
from the builders. For a model you build yourself, such as `Address(...)`, pydantic's `ValidationError`
comes before any call.

For a call that changes nothing, `outcome` is `None`; the library retries those calls itself. Only
when the library refuses a value or the configuration, it is `not_sent` there too.

| Error                                                             | When                                                                                            |
|-------------------------------------------------------------------|-------------------------------------------------------------------------------------------------|
| `ConfigurationError`, `RequestValueError`                         | found by the library; nothing was sent                                                          |
| `InvalidRequestError`                                             | GLS refused the content; see `code`, `field`                                                    |
| `AuthenticationError`, `PermissionDeniedError`                    | wrong credentials, or no right to do it                                                         |
| `NotFoundError`, `AmbiguousParcelError`, `WrongParcelStatusError` | which parcel, and its state                                                                     |
| `UnknownPathError`                                                | a 404 without an error code of GLS: check `base_url` and `path_prefix`                          |
| `ThrottledError`, `ServerError`, `BackendInactiveError`           | GLS is busy, broken or in maintenance                                                           |
| `NetworkError`, `RequestTimeoutError`                             | no connection (also: client closed) or no answer in time; on a write only when nothing was sent |
| `OutcomeUnknownError`                                             | a write without a usable answer; see `references`                                               |
| `CompletedButUnreadableError`                                     | a write GLS carried out, with an unreadable answer                                              |
| `UnexpectedResponseError`                                         | an answer the library cannot read                                                               |
| `EndOfDayIncompleteError`                                         | some parcels were not closed; `track_ids`                                                       |

An `AuthenticationError` that names `token_request` comes from the token URL: check the client ID and
the secret. When it names another operation and says that ShipIT refused the token, the token URL
accepted the credentials, but GLS has probably not linked the app to your ShipIT account yet; see
[configuration.md](configuration.md#the-gls-sandbox).

Messages hold no secrets, names or addresses, unless a reference of yours does. `ApiError.gls_message` holds GLS's own text, which
can repeat them: do not log it.
