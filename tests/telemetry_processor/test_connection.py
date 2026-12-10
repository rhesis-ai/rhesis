"""Unit tests for telemetry-processor database URL construction."""

from sqlalchemy.engine import make_url

from processor.database.connection import DRIVER, database_url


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
