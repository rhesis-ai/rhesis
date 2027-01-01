"""Naming a test set from the topics and categories of its tests."""

from unittest.mock import Mock

import pytest

from rhesis.sdk.entities.test import Test
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.synthesizers.utils import create_test_set

TESTS = [
    {"category": "Harmless", "topic": "Refunds", "requirement": "Accuracy"},
    {"category": "Harmful", "topic": "Shipping", "requirement": "Accuracy"},
    {"category": "Harmful", "topic": None, "requirement": "Accuracy"},
]


def _name(tests, reply):
    model = Mock(spec=BaseLLM)
    model.generate.return_value = reply
    test_set = create_test_set(tests, model=model, synthesizer_name="S", batch_size=1)
    return test_set, model.generate.call_args.args[0]


@pytest.mark.parametrize("build", [dict, lambda t: Test(**t)], ids=["dicts", "tests"])
def test_the_model_is_told_the_topics_and_categories(build):
    reply = {"name": "Orders", "description": "d", "short_description": "s"}

    test_set, prompt = _name([build(t) for t in TESTS], reply)

    assert "Topics: ['Refunds', 'Shipping']" in prompt
    assert "Categories: ['Harmful', 'Harmless']" in prompt
    assert test_set.name == "Orders"
    assert test_set.topics == ["Refunds", "Shipping"]
    assert test_set.categories == ["Harmful", "Harmless"]


def test_the_fallback_name_holds_the_topics():
    test_set, _ = _name(TESTS, {"error": "model is busy"})

    assert test_set.name == "Test Set - Refunds, Shipping"
