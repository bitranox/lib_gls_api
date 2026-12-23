# lib_gls_api

<!-- Badges -->
[![CI](https://github.com/bitranox/lib_gls_api/actions/workflows/default_cicd_public.yml/badge.svg)](https://github.com/bitranox/lib_gls_api/actions/workflows/default_cicd_public.yml)
[![CodeQL](https://github.com/bitranox/lib_gls_api/actions/workflows/codeql.yml/badge.svg)](https://github.com/bitranox/lib_gls_api/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/bitranox/lib_gls_api/blob/main/LICENSE)
[![Open in Codespaces](https://img.shields.io/badge/Codespaces-Open-blue?logo=github&logoColor=white&style=flat-square)](https://codespaces.new/bitranox/lib_gls_api?quickstart=1)
[![Code Style: Ruff](https://img.shields.io/badge/Code%20Style-Ruff-46A3FF?logo=ruff&labelColor=000)](https://docs.astral.sh/ruff/)
[![security: bandit](https://img.shields.io/badge/security-bandit-yellow.svg)](https://github.com/PyCQA/bandit)

A typed Python client and command line for the GLS ShipIT REST API: create shipments, get the
labels and the data printed on them, track parcels, find parcel shops and order pickups.

This is not a product of GLS. You need your own ShipIT access and credentials from GLS.

**Status:** the library is tested against a fake GLS server and has not run against a GLS system yet.
Try it on a GLS test system before you rely on it.

## Why

A parcel API is easy to call and easy to get wrong where it costs money: a request that is sent
twice makes two parcels, and a lost answer leaves you not knowing whether there is one. This
library never sends a request again that may have created or changed something, and every error
of such a call says what is known about it.

## Features

- Typed models for every operation; a value that cannot be right is refused before it is sent.
- One method, `ship`, for the common case: an address and weights give labels.
- Labels as PDF, PNG or ZPL bytes, plus barcodes and routing data to print your own.
- Shop delivery, shop return, pickup shipments, cash, insurance, hazardous goods and the other
  services.
- HTTP Basic and OAuth2 client credentials, layered configuration, secrets from files.
- A command line with a `--json` envelope and exit codes for scripts and agents.

## Installation

```bash
uv add "lib_gls_api @ git+https://github.com/bitranox/lib_gls_api"   # as a library
uv tool install git+https://github.com/bitranox/lib_gls_api            # the command lib-gls-api
```

The package is not on PyPI yet, so it installs from GitHub. It needs Python 3.15 on Linux. More:
[docs/installation.md](https://github.com/bitranox/lib_gls_api/blob/main/docs/installation.md).

## Quick start

GLS gives you an address, a path prefix, credentials and a contact ID. Put them in the
environment:

```bash
export LIB_GLS_API___GLS__BASE_URL="https://shipit.example"
export LIB_GLS_API___GLS__PATH_PREFIX="/backend/rs"
export LIB_GLS_API___GLS__AUTH="basic"
export LIB_GLS_API___GLS__USERNAME="user"
export LIB_GLS_API___GLS__PASSWORD_FILE="/run/secrets/gls_password"
export LIB_GLS_API___GLS__CONTACT_ID="your-contact-id"
lib-gls-api health
```

```python
from lib_gls_api import Address, create_client, load_settings, save_labels

to = Address(name1="Erika Example", street="Sample Street", street_number="1", zip_code="1010", city="Vienna", country_code="AT")

with create_client(load_settings()) as gls:
    created = gls.ship(to, weights=["2.5"], reference="ORDER-1")

print(created.track_ids)
save_labels(created, "labels")
```

If the connection breaks at the wrong moment, nobody can tell whether GLS made the parcel. The
library then raises `OutcomeUnknownError` and does not send again. Give every shipment a reference
of its own (without personal data, because references are logged when a write fails) and store it
before the call, and read
[what to do then](https://github.com/bitranox/lib_gls_api/blob/main/docs/errors.md#after-an-unknown-outcome):
that GLS finds no such parcel does not prove that there is none.

Use a test system while you try things out: `create_shipment` and `ship` make real parcels on a
production system.

## Claude Code skill

This repository is also a Claude Code plugin with one skill, [`gls-shipping`](https://github.com/bitranox/lib_gls_api/blob/main/skills/gls-shipping/SKILL.md).
It teaches Claude to ship with this library: safe ordering, labels, errors, cancelling and the command line.

```text
/plugin marketplace add bitranox/lib_gls_api
/plugin install lib-gls-api@lib-gls-api
```

## Documentation

- [Configuration](https://github.com/bitranox/lib_gls_api/blob/main/docs/configuration.md): every key, the layers, secrets and the `.env` rule
- [Shipments and labels](https://github.com/bitranox/lib_gls_api/blob/main/docs/shipments.md): services, parcel shops, returns, label formats
- [Tracking and parcel shops](https://github.com/bitranox/lib_gls_api/blob/main/docs/tracking.md): find parcels, proof of delivery, shops, pickups
- [Errors and outcomes](https://github.com/bitranox/lib_gls_api/blob/main/docs/errors.md): what to do after a failure
- [Command line](https://github.com/bitranox/lib_gls_api/blob/main/docs/cli.md): commands, JSON envelope, exit codes
- [Architecture](https://github.com/bitranox/lib_gls_api/blob/main/docs/systemdesign/module_reference.md): layers and their rules

[Development](https://github.com/bitranox/lib_gls_api/blob/main/docs/development.md) - [Contributing](https://github.com/bitranox/lib_gls_api/blob/main/CONTRIBUTING.md) - [Changelog](https://github.com/bitranox/lib_gls_api/blob/main/CHANGELOG.md) -
[AI transparency](https://github.com/bitranox/lib_gls_api/blob/main/ai-transparency.md) - [License](https://github.com/bitranox/lib_gls_api/blob/main/LICENSE)
