"""A pushed or exported test set keeps each test's parameters."""

from rhesis.sdk.entities import Test
from rhesis.sdk.entities.records import record_of


def _test(**kwargs) -> Test:
    return Test(requirement="r", topic="t", input="x", **kwargs)


def test_parameters_are_sent():
    assert record_of(_test(test_parameters={"account": "A-17"}))["test_parameters"] == {
        "account": "A-17"
    }


def test_a_test_without_parameters_sends_none():
    assert "test_parameters" not in record_of(_test())
