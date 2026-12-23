# Architecture

Ports and adapters. An inner layer never imports an outer one; `import-linter` checks it
(`[tool.importlinter]` in `pyproject.toml`). From the outside in:

| Layer                | Holds                                                              |
|----------------------|--------------------------------------------------------------------|
| `__main__`           | starts the command line for `python -m lib_gls_api`                |
| `cli`                | the command line: parsing, the JSON envelope, exit codes           |
| `typed_click`        | the few names of rich-click the command line uses, typed           |
| `commands`           | what a command does beyond one client call, without click          |
| `composition`        | builds a client from settings                                      |
| `labels`             | writes documents to files                                          |
| `client`             | `GlsClient`: one method per operation                              |
| `builders`           | shipments for the common cases                                     |
| `cancellation`       | cancels several parcels and says what became of each               |
| `shop_stream`        | reads the parcel shops of a country one at a time                  |
| `models`             | pydantic models of requests and answers                            |
| `adapters`, `config` | HTTP, authentication, files, layered configuration                 |
| `application`        | what an operation is (`OperationSpec`), retry rules, ports         |
| `domain`             | errors, enumerations, text rules; none of the runtime dependencies |
| `__init__conf__`     | name, version and the other package metadata                       |

`builders`, `cancellation` and `shop_stream` are side by side: none imports another. The list is
complete: a new module fails the check until it has a place. Three more contracts keep the runtime
dependencies out of `domain` and `application`, the adapters and `httpx2` out of the client and the
three modules below it (they know the `GlsTransport` port only), and click out of `commands`.

## The rules that shape it

**A write is sent once.** Every operation says whether it is repeatable. The transport retries
only repeatable ones; for a write, a failure after the request may have left is reported as
`unknown`, never retried. A write whose caller gave up before the first byte left never leaves:
caller and worker thread settle that in one `Handover`. This is why the retry decision lives in `application` and `adapters`,
and why errors carry an `Outcome`.

**Nothing from outside is trusted.** Answers are parsed by lenient models (GLS's key casing
varies), bounded in size, and a parcel shop list of a whole country is read one shop at a time so
memory does not grow with it. A TrackID never chooses a folder, and text from GLS is made
printable before it reaches a log or a terminal.

**Secrets go only where the user said.** The `.env` trust rule
([configuration.md](../configuration.md)), no environment proxy for plain http, and no values in
error messages.
