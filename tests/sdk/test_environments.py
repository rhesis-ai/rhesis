"""Environment names shared by the SDK and the backend, including a checkout's own."""

from rhesis.environments import (
    checkout_environment,
    is_checkout_environment,
    is_local_environment,
    is_valid_environment,
    new_checkout_id,
)


def test_a_checkout_has_its_own_local_environment():
    checkout_id = new_checkout_id()
    environment = checkout_environment(checkout_id)
    assert environment == f"local-{checkout_id}"
    assert is_checkout_environment(environment) and is_local_environment(environment)
    assert is_valid_environment(environment)


def test_no_checkout_id_falls_back_to_plain_local():
    assert checkout_environment(None) == "local"
    assert checkout_environment("Bad Id!") == "local"


def test_only_known_names_are_valid():
    assert all(is_valid_environment(e) for e in ("production", "staging", "development", "local"))
    for bad in ("nowhere", "local-", "local-UPPER123", "local-a b c d e f", "local-" + "a" * 17):
        assert not is_valid_environment(bad)
