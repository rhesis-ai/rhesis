"""OTLP/HTTP trace ingest for the OpenTelemetry GenAI semantic conventions.

Decoding, translation and responses for ``POST /telemetry/v1/traces``
(:mod:`rhesis.backend.app.routers.telemetry_otlp`), and the worker step that
joins conversation turns arriving under separate trace ids.
"""
