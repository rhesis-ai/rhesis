"""The backend saves tests through the SDK's ``TestSpec``. Until the migration moves every
test onto it, a multi-turn configuration that saves today must still save once it is read
as a simulation with a goal, and one that is refused must still be refused."""

import pytest
from pydantic import ValidationError

from rhesis.backend.app.schemas.multi_turn_test_config import MultiTurnTestConfig
from rhesis.sdk.spec import Expect, Simulation, TestSpec
from tests.backend.schemas.test_multi_turn_config_rules import CASES

SIMULATION_FIELDS = ("instructions", "scenario", "min_turns", "max_turns")
EXPECT_FIELDS = ("goal", "restrictions")


def as_spec(config: dict) -> TestSpec:
    """A multi-turn configuration read as the new shape: no turns, a simulation, a goal."""
    simulation = {key: config[key] for key in SIMULATION_FIELDS if key in config}
    expect = {key: config[key] for key in EXPECT_FIELDS if key in config}
    return TestSpec(simulation=Simulation(**simulation), expect=Expect(**expect))


def saves(build, config) -> bool:
    try:
        build(config)
        return True
    except (ValidationError, ValueError):
        return False


@pytest.mark.unit
@pytest.mark.parametrize("config", CASES)
def test_a_multi_turn_config_saves_as_a_spec_exactly_when_it_saves_today(config):
    assert saves(as_spec, config) == saves(MultiTurnTestConfig.model_validate, config)


@pytest.mark.unit
def test_the_turn_limits_match():
    old = MultiTurnTestConfig.model_fields
    new = Simulation.model_fields
    assert new["max_turns"].default == old["max_turns"].default
    for field in ("min_turns", "max_turns"):
        assert new[field].metadata == old[field].metadata
