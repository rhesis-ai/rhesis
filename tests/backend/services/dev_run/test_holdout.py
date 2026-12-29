"""Which tests a file's holdout picks, and what a run says about their number."""

import pytest

from rhesis.backend.app.services.dev_run.holdout import is_held_out
from rhesis.backend.app.services.dev_run.start import too_few_tests_note

pytestmark = pytest.mark.unit

KEYS = [f"test-{n}" for n in range(1000)]


def test_about_the_share_is_held_out():
    assert 200 < sum(is_held_out(key, 0.25) for key in KEYS) < 300


def test_a_larger_share_only_adds_tests():
    quarter = {key for key in KEYS if is_held_out(key, 0.25)}
    assert quarter < {key for key in KEYS if is_held_out(key, 0.5)}


def test_which_tests_never_changes():
    """Stored runs work it out again from the key, so the rule can't change."""
    assert [key for key in KEYS[:12] if is_held_out(key, 0.25)] == ["test-0", "test-3"]


@pytest.mark.parametrize("key, share", [(None, 0.5), ("a", None)])
def test_without_a_key_or_a_holdout_nothing_is(key, share):
    assert not is_held_out(key, share)


@pytest.mark.parametrize(
    "tests, held_out, says",
    [
        (30, 8, None),
        (30, 0, None),
        (30, 4, "Only 4 of the 30 tests are held out"),
        (8, 3, "With 5 tests besides the 3 held out"),
        (2, 0, "With 2 tests, comparing"),
    ],
)
def test_the_note_before_a_run(tests, held_out, says):
    note = too_few_tests_note(tests, held_out)
    assert note.startswith(says) if says else note is None
