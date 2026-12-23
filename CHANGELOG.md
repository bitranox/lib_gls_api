# Changelog

All notable changes to this project will be documented in this file following
the [Keep a Changelog](https://keepachangelog.com/) format.

## [Unreleased]

## [0.1.1] - 2026-12-24

### Changed

- Python 3.15 on Linux is the only supported platform. Earlier Python versions, the free-threaded
  builds, Windows and macOS are no longer supported.
- `click` 8.5.1 or newer is a dependency of its own.

### Added

- Typed client for the GLS ShipIT REST API: shipments, labels and label data, validation,
  cancellation of a parcel or a whole shipment, reprint, weight update, allowed services, end of day, tracking, proof of
  delivery, parcel shops and pickup orders.
- Command line `lib-gls-api` with a `--json` envelope and exit codes 0, 1 and 2.
- Layered configuration with HTTP Basic and OAuth2 client credentials.
- When ShipIT refuses an issued token, the error names the likely cause: GLS has not linked the app.
- Claude Code plugin with the skill `gls-shipping`.
