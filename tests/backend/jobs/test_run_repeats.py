"""Repeats inside one run: every test once, then again, each result tagged with its repeat."""

from types import SimpleNamespace

from rhesis.backend.app.services.telemetry.linking_service import _repeat_of
from rhesis.backend.jobs.execution.engine import plays_of


def test_a_span_names_its_repeat_and_repeat_zero_may_not():
    assert _repeat_of(SimpleNamespace(attributes={"rhesis.test.repeat": 2})) == 2
    assert _repeat_of(SimpleNamespace(attributes={})) == 0
    assert _repeat_of(SimpleNamespace(attributes={"rhesis.test.repeat": "x"})) == 0


def test_plays_are_every_test_then_again():
    tests = [SimpleNamespace(id="a"), SimpleNamespace(id="b")]

    assert [play.key for play in plays_of(tests, 2)] == [("a", 0), ("b", 0), ("a", 1), ("b", 1)]


def test_one_repeat_is_one_play_per_test():
    assert [play.key for play in plays_of([SimpleNamespace(id="a")], 1)] == [("a", 0)]
