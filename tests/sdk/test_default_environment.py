"""An agent started in a checkout `rhesis connect` set up registers in that checkout's
environment, even when nothing loaded RHESIS_ENVIRONMENT."""

import json

import pytest

from rhesis.sdk.clients.rhesis import default_environment

CHECKOUT = "ab12cd34"


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.delenv("RHESIS_ENVIRONMENT", raising=False)
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _settings(root, **values):
    (root / ".rhesis").mkdir(exist_ok=True)
    (root / ".rhesis" / "settings.local.json").write_text(json.dumps(values))


def test_a_set_up_checkout_names_its_environment(checkout):
    _settings(checkout, checkout_id=CHECKOUT)
    assert default_environment() == f"local-{CHECKOUT}"


def test_found_from_a_subfolder(checkout, monkeypatch):
    _settings(checkout, checkout_id=CHECKOUT)
    (checkout / "app").mkdir()
    monkeypatch.chdir(checkout / "app")
    assert default_environment() == f"local-{CHECKOUT}"


def test_the_variable_wins(checkout, monkeypatch):
    _settings(checkout, checkout_id=CHECKOUT)
    monkeypatch.setenv("RHESIS_ENVIRONMENT", "staging")
    assert default_environment() == "staging"


@pytest.mark.parametrize("values", [{}, {"checkout_id": "Not An Id"}], ids=["none", "bad"])
def test_without_a_checkout_id_it_stays_development(checkout, values):
    _settings(checkout, **values)
    assert default_environment() == "development"
