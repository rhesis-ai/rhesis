# Changelog

All notable changes to `rhesis-backend-ee` will be documented here.

## [Unreleased]

### Removed

- OTLP trace ingest (`otlp/`) and the `otlp_ingest` feature. The route moved into the core backend, and with it the `googleapis-common-protos`, `opentelemetry-proto` and `protobuf` dependencies.

## [0.7.0] - 2026-05-06

### Added

- Initial package scaffold under `ee/backend/`.
- `bootstrap(app)` entry point called by core at startup via `ee_bootstrap.py`.
- Registered with the platform release tool (`ee-backend` component).
