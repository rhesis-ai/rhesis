import pytest

from rhesis.sdk.models.request_timeout import (
    resolve_request_timeout,
    scoped_request_timeout,
    resolve_remaining_budget
)

def test_scoped_timeout():
    # Verify that a scoped timeout takes precedence over the default timeout.
    with scoped_request_timeout(lambda: 150.0):
        timeout = resolve_request_timeout(300.0)

    assert timeout == 150.0


def test_default_timeout():
    # Verify that the default timeout is used when no scoped timeout is set.
    timeout = resolve_request_timeout(300.0)

    assert timeout == 300.0


def test_timeout_restoration():
    # Verify the default timeout before entering the context
    assert resolve_request_timeout(300.0) == 300.0

    with scoped_request_timeout(lambda: 150.0):
        # Verify the scoped timeout overrides the default
        assert resolve_request_timeout(300.0) == 150.0

    # Verify the default timeout is restored after exiting
    assert resolve_request_timeout(300.0) == 300.0

def test_default_remaining_budget():
    assert resolve_remaining_budget() is None


def test_scoped_remaining_budget():
    with scoped_request_timeout(
        lambda: 150.0,
        remaining_budget=lambda: 450.0,
    ):
        assert resolve_request_timeout(300.0) == 150.0
        assert resolve_remaining_budget() == 450.0


def test_remaining_budget_restoration():
    with scoped_request_timeout(
        lambda: 150.0,
        remaining_budget=lambda: 450.0,
    ):
        assert resolve_remaining_budget() == 450.0

    assert resolve_remaining_budget() is None


def test_nested_remaining_budget():
    with scoped_request_timeout(
        lambda: 150.0,
        remaining_budget=lambda: 450.0,
    ):
        with scoped_request_timeout(
            lambda: 75.0,
            remaining_budget=lambda: 100.0,
        ):
            assert resolve_remaining_budget() == 100.0

        assert resolve_remaining_budget() == 450.0


def test_nested_timeout_inherits_remaining_budget():
    with scoped_request_timeout(
        lambda: 150.0,
        remaining_budget=lambda: 450.0,
    ):
        with scoped_request_timeout(lambda: 75.0):
            assert resolve_request_timeout(300.0) == 75.0
            assert resolve_remaining_budget() == 450.0

        assert resolve_request_timeout(300.0) == 150.0
        assert resolve_remaining_budget() == 450.0

    assert resolve_request_timeout(300.0) == 300.0
    assert resolve_remaining_budget() is None
