"""``TestSpec.summary``: a test as short text for prompts."""

from rhesis.sdk.spec.examples import given_history, history_then_simulation, one_turn


def test_a_question_shows_its_input_and_expected_answer():
    spec = one_turn()

    lines = spec.summary().splitlines()

    assert lines[0] == f"User: {spec.turns[0].input}"
    assert lines[1] == f"Expected answer: {spec.turns[0].expect.response}"


def test_given_replies_are_marked():
    spec = given_history()

    summary = spec.summary()

    given = next(turn for turn in spec.turns if turn.is_given)
    assert f"Assistant (given): {given.reply}" in summary


def test_a_simulation_shows_its_limit_and_goal():
    spec = history_then_simulation()

    summary = spec.summary()

    assert f"up to {spec.simulation.max_turns} turns" in summary
    assert f"Goal: {spec.expect.goal}" in summary
