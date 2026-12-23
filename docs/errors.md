# Errors and outcomes

Every error is a `GlsError`. After a call that creates or changes something, `error.outcome` says
what is known:

| `outcome`   | Meaning                                    | What to do                         |
|-------------|--------------------------------------------|------------------------------------|
| `not_sent`  | GLS never got the request                  | fix the cause, then send it again  |
| `refused`   | GLS said no; nothing was done              | fix the request                    |
| `unknown`   | it may or may not have been carried out    | **look it up before repeating it** |
| `completed` | it was carried out, the answer is unusable | do not repeat it                   |

`OutcomeUnknownError` and `CompletedButUnreadableError` carry `references`, your own references of
the request, to search for at GLS. For a parcel that was made but whose label is lost,
`reprint_parcel` makes a new one.

```python
from lib_gls_api import Address, GlsError, Outcome, create_client, load_settings

to = Address(name1="Erika Example", street="Sample Street", zip_code="1010", city="Vienna", country_code="AT")

with create_client(load_settings()) as gls:
    try:
        gls.ship(to, weights=["2"], reference="ORDER-4")
    except GlsError as error:
        if error.outcome is Outcome.UNKNOWN:
            ...  # search for ORDER-4 before trying again
        raise
```

A value GLS cannot take, such as a weight of 0.05 kg, is a `RequestValueError` from the client and
from the builders. A model you build yourself, such as `Address(...)`, raises pydantic's
`ValidationError` instead, before any call.

`outcome` is `None` for calls that change nothing; those are retried by the library.

| Error                                                             | When                                                                                            |
|-------------------------------------------------------------------|-------------------------------------------------------------------------------------------------|
| `ConfigurationError`, `RequestValueError`                         | found by the library; nothing was sent                                                          |
| `InvalidRequestError`                                             | GLS refused the content; see `code`, `field`                                                    |
| `AuthenticationError`, `PermissionDeniedError`                    | wrong credentials, or no right to do it                                                         |
| `NotFoundError`, `AmbiguousParcelError`, `WrongParcelStatusError` | which parcel, and its state                                                                     |
| `ThrottledError`, `ServerError`, `BackendInactiveError`           | GLS is busy, broken or in maintenance                                                           |
| `NetworkError`, `RequestTimeoutError`                             | no connection (also: client closed) or no answer in time; on a write only when nothing was sent |
| `OutcomeUnknownError`                                             | a write without a usable answer; see `references`                                               |
| `CompletedButUnreadableError`                                     | a write GLS carried out, with an unreadable answer                                              |
| `UnreadableAnswerError`                                           | an answer the library cannot read                                                               |
| `EndOfDayIncompleteError`                                         | some parcels were not closed; `track_ids`                                                       |

Messages hold no secrets, names or addresses. `ApiError.gls_message` holds GLS's own text, which
can repeat them: do not log it.
