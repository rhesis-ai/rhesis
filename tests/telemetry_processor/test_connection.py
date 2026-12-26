"""Unit tests for telemetry-processor database URL construction."""

import logging

from processor.database import connection
from processor.database.connection import DRIVER, DatabaseManager, database_url
from sqlalchemy.engine import make_url


def test_database_url_encodes_special_chars_in_password(monkeypatch):
    monkeypatch.delenv("ANALYTICS_DATABASE_URL", raising=False)
    monkeypatch.setenv("ANALYTICS_DB_USER", "analytics-user")
    monkeypatch.setenv("ANALYTICS_DB_PASS", "p@ss:word/1?a#b%41c+d e")
    monkeypatch.setenv("ANALYTICS_DB_HOST", "db.internal")
    monkeypatch.setenv("ANALYTICS_DB_PORT", "5433")
    monkeypatch.setenv("ANALYTICS_DB_NAME", "rhesis-analytics")

    parsed = make_url(database_url())

    assert parsed.drivername == DRIVER
    assert parsed.username == "analytics-user"
    assert parsed.password == "p@ss:word/1?a#b%41c+d e"
    assert parsed.host == "db.internal"
    assert parsed.port == 5433
    assert parsed.database == "rhesis-analytics"


def test_database_url_encodes_special_chars_in_user(monkeypatch):
    monkeypatch.delenv("ANALYTICS_DATABASE_URL", raising=False)
    monkeypatch.setenv("ANALYTICS_DB_USER", "user@tenant:1%20")
    monkeypatch.setenv("ANALYTICS_DB_PASS", "secret")
    monkeypatch.setenv("ANALYTICS_DB_HOST", "postgres-analytics")
    monkeypatch.setenv("ANALYTICS_DB_PORT", "5432")
    monkeypatch.setenv("ANALYTICS_DB_NAME", "rhesis-analytics")

    parsed = make_url(database_url())

    assert parsed.drivername == DRIVER
    assert parsed.username == "user@tenant:1%20"
    assert parsed.password == "secret"
    assert parsed.host == "postgres-analytics"
    assert parsed.port == 5432
    assert parsed.database == "rhesis-analytics"


def test_database_url_preserves_explicit_analytics_database_url(monkeypatch):
    monkeypatch.setenv(
        "ANALYTICS_DATABASE_URL",
        "postgresql://explicit_user:p%40ss@explicit-host:5439/explicit_db",  # trufflehog:ignore
    )

    parsed = make_url(database_url())

    assert parsed.drivername == DRIVER
    assert parsed.username == "explicit_user"
    assert parsed.password == "p@ss"
    assert parsed.host == "explicit-host"
    assert parsed.port == 5439
    assert parsed.database == "explicit_db"


def test_database_url_defaults(monkeypatch):
    for var in (
        "ANALYTICS_DATABASE_URL",
        "ANALYTICS_DB_USER",
        "ANALYTICS_DB_PASS",
        "ANALYTICS_DB_HOST",
        "ANALYTICS_DB_PORT",
        "ANALYTICS_DB_NAME",
    ):
        monkeypatch.delenv(var, raising=False)

    parsed = make_url(database_url())

    assert parsed.drivername == DRIVER
    assert parsed.username == "analytics-user"
    assert parsed.password == "analytics-password"
    assert parsed.host == "postgres-analytics"
    assert parsed.port == 5432
    assert parsed.database == "rhesis-analytics"


def test_mask_url_masks_passwords_with_colons_and_at_signs():
    manager = object.__new__(DatabaseManager)
    expected = "postgresql+psycopg://analytics-user:***@db.internal:5432/rhesis-analytics"

    for secret in ("secret", "p:ss:word", "p@ss", "p@ss:word"):
        url = f"postgresql+psycopg://analytics-user:{secret}@db.internal:5432/rhesis-analytics"
        masked = manager._mask_url(url)
        assert masked == expected
        assert secret not in masked


def test_mask_url_preserves_url_without_password():
    manager = object.__new__(DatabaseManager)
    url = "postgresql+psycopg://analytics-user@db.internal:5432/rhesis-analytics"
    assert manager._mask_url(url) == url


def test_initialize_engine_logs_masked_url(monkeypatch, caplog):
    monkeypatch.setenv(
        "ANALYTICS_DATABASE_URL",
        "postgresql://analytics-user:p:ss@word"  # trufflehog:ignore
        "@db.internal:5432/rhesis-analytics",
    )
    monkeypatch.setattr(connection, "create_engine", lambda *args, **kwargs: object())
    monkeypatch.setattr(connection, "sessionmaker", lambda *args, **kwargs: object())

    manager = object.__new__(DatabaseManager)
    with caplog.at_level(logging.INFO, logger=connection.logger.name):
        manager._initialize_engine()

    expected = "postgresql+psycopg://analytics-user:***@db.internal:5432/rhesis-analytics"
    assert "p:ss@word" not in caplog.text
    assert expected in caplog.text
