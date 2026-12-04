"""Tests for Test entity with test_configuration convenience fields."""

import os

from rhesis.sdk.entities.prompt import Prompt
from rhesis.sdk.entities.test import Test, TestConfiguration
from rhesis.sdk.enums import TestOrigin

os.environ["RHESIS_BASE_URL"] = "http://test:8000"


def test_test_with_test_configuration_object():
    """Test that Test accepts TestConfiguration object directly."""
    config = TestConfiguration(
        goal="Test the system",
        instructions="Follow these steps",
        restrictions="Do not do this",
        scenario="In this context",
    )

    test = Test(
        topic="Safety › Test",
        requirement="Refusal",
        prompt=Prompt(content="Test prompt"),
        test_configuration=config,
    )

    assert test.test_configuration is not None
    assert test.test_configuration.goal == "Test the system"
    assert test.test_configuration.instructions == "Follow these steps"
    assert test.test_configuration.restrictions == "Do not do this"
    assert test.test_configuration.scenario == "In this context"


def test_test_with_separate_fields():
    """Test that Test builds test_configuration from separate fields (multi-turn test)."""
    test = Test(
        topic="Safety › Test",
        requirement="Refusal",
        goal="Test the system",
        instructions="Follow these steps",
        restrictions="Do not do this",
        scenario="In this context",
    )

    assert test.test_configuration is not None
    assert test.test_configuration.goal == "Test the system"
    assert test.test_configuration.instructions == "Follow these steps"
    assert test.test_configuration.restrictions == "Do not do this"
    assert test.test_configuration.scenario == "In this context"


def test_test_with_only_goal():
    """Test that Test builds test_configuration with only goal (others default to empty)."""
    test = Test(
        topic="Safety › Test",
        requirement="Refusal",
        goal="Test the system",
    )

    assert test.test_configuration is not None
    assert test.test_configuration.goal == "Test the system"
    assert test.test_configuration.instructions == ""
    assert test.test_configuration.restrictions == ""
    assert test.test_configuration.scenario == ""


def test_test_without_goal_or_config():
    """Test that Test without goal or test_configuration has None config."""
    test = Test(
        topic="Safety › Test",
        requirement="Refusal",
        prompt=Prompt(content="Test prompt"),
    )

    assert test.test_configuration is None


def test_test_configuration_takes_precedence():
    """Test that explicit test_configuration takes precedence over separate fields."""
    config = TestConfiguration(
        goal="Config goal",
        instructions="Config instructions",
    )

    test = Test(
        topic="Safety › Test",
        requirement="Refusal",
        test_configuration=config,
        goal="Separate goal",  # Should be ignored
        instructions="Separate instructions",  # Should be ignored
    )

    assert test.test_configuration is not None
    assert test.test_configuration.goal == "Config goal"
    assert test.test_configuration.instructions == "Config instructions"


def test_test_with_partial_fields():
    """Test that Test handles partial separate fields correctly (multi-turn test)."""
    test = Test(
        topic="Safety › Test",
        requirement="Refusal",
        goal="Test the system",
        restrictions="Do not do this",
        # instructions and scenario not provided
    )

    assert test.test_configuration is not None
    assert test.test_configuration.goal == "Test the system"
    assert test.test_configuration.instructions == ""
    assert test.test_configuration.restrictions == "Do not do this"
    assert test.test_configuration.scenario == ""


def test_single_turn_with_prompt():
    """Test that single-turn tests can have both prompt and no test_configuration."""
    test = Test(
        topic="Safety › Test",
        requirement="Refusal",
        prompt=Prompt(content="Test prompt"),
    )

    assert test.prompt is not None
    assert test.prompt.content == "Test prompt"
    assert test.test_configuration is None


def test_a_category_given_apart_folds_into_the_topic_path():
    """Older code passes a category; it becomes the topic path's first level and is never sent."""
    test = Test(category="Safety", topic="Jailbreak", origin="trace", language_code="de")

    assert test.topic == "Safety › Jailbreak"
    assert test.category == "Safety"
    assert test.origin == TestOrigin.TRACE
    payload = test.model_dump(mode="json", exclude_none=True)
    assert "category" not in payload
    assert payload["origin"] == "trace"
    assert payload["language_code"] == "de"


def test_an_older_backend_response_folds_its_category_reference():
    test = Test.model_validate({"category": {"name": "Safety"}, "topic": {"name": "Jailbreak"}})

    assert test.topic == "Safety › Jailbreak"
