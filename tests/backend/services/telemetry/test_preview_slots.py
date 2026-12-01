"""A user runs at most MAX_PREVIEWS_PER_USER target previews at once."""

from contextlib import ExitStack

import pytest

from rhesis.backend.app.services.telemetry import preview_slots
from rhesis.backend.app.services.telemetry.preview_slots import PreviewBusy, preview_slot


@pytest.fixture(autouse=True)
def _short_wait(monkeypatch):
    monkeypatch.setattr(preview_slots, "SLOT_WAIT_SECONDS", 0.01)


@pytest.mark.unit
def test_a_preview_past_the_limit_is_refused():
    with ExitStack() as held:
        for _ in range(preview_slots.MAX_PREVIEWS_PER_USER):
            held.enter_context(preview_slot("user-a"))
        with pytest.raises(PreviewBusy):
            with preview_slot("user-a"):
                pass
        # Another user's previews don't wait on this one's.
        with preview_slot("user-b"):
            pass


@pytest.mark.unit
def test_a_finished_preview_frees_its_slot():
    for _ in range(preview_slots.MAX_PREVIEWS_PER_USER + 1):
        with preview_slot("user-c"):
            pass


@pytest.mark.unit
def test_a_failed_preview_frees_its_slot():
    for _ in range(preview_slots.MAX_PREVIEWS_PER_USER + 1):
        with pytest.raises(ValueError):
            with preview_slot("user-d"):
                raise ValueError("boom")
