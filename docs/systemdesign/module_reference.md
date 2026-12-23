# Architecture

Ports and adapters. An inner layer never imports an outer one; `import-linter` checks it
(`[tool.importlinter]` in `pyproject.toml`). From the outside in:

| Layer                | Holds                                                      |
|----------------------|------------------------------------------------------------|
| `cli`                | the command line: parsing, the JSON envelope, exit codes   |
| `commands`           | what a command does beyond one client call, without click  |
| `composition`        | builds a client from settings                              |
| `labels`             | writes documents to files                                  |
| `client`             | `GlsClient`: one method per operation                      |
| `builders`           | shipments for the common cases                             |
| `models`             | pydantic models of requests and answers                    |
| `adapters`, `config` | HTTP, authentication, files, layered configuration         |
| `application`        | what an operation is (`OperationSpec`), retry rules, ports |
| `domain`             | errors, enumerations, text rules; no third-party imports   |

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
