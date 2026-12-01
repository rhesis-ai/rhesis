"""The tags on a test set's tests, which is where ``tests_tagged`` names come from."""

import os
from unittest.mock import MagicMock, patch

import pytest

from rhesis.sdk.entities.test_set import TestSet

os.environ["RHESIS_BASE_URL"] = "http://test:8000"


def test_each_tag_comes_back_with_its_test_count():
    with patch("requests.request") as request:
        request.return_value = MagicMock(
            json=MagicMock(
                return_value=[
                    {"name": "smoke", "test_count": 12},
                    {"name": "regression", "test_count": 40},
                ]
            )
        )
        tags = TestSet(id="ts-1", name="Safety").test_tags()

    assert [(t.name, t.test_count) for t in tags] == [("smoke", 12), ("regression", 40)]
    assert str(tags[0]) == "smoke (12)"
    assert request.call_args.kwargs["url"].endswith("/test_sets/ts-1/test-tags")


def test_no_tags_means_the_set_can_only_run_whole():
    with patch("requests.request") as request:
        request.return_value = MagicMock(json=MagicMock(return_value=[]))
        assert TestSet(id="ts-1", name="Safety").test_tags() == []


def test_a_set_with_no_id_cannot_be_asked():
    with pytest.raises(ValueError, match="must be set"):
        TestSet(name="Unsaved").test_tags()
