import pytest

from rhesis.sdk.models.request_timeout import (
    resolve_request_timeout,
    scoped_request_timeout,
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
