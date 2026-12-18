"""Tests for the explorer JSONB metadata schemas.

Covers the contract every call site in crud/explorer.py and services/explorer/* relies
on: parse_* is total (never raises, even on garak-shaped or garbage input).
"""

import uuid

import pytest

from rhesis.backend.app.schemas.explorer_metadata import (
    TOPIC_MARKER_LABEL,
    ExplorerAdaptiveSettings,
    ExplorerTestMetadata,
    ExplorerTestSetAttributes,
    parse_explorer_adaptive_settings,
    parse_explorer_test_metadata,
    parse_explorer_test_set_attributes,
    topic_marker_metadata,
)


@pytest.mark.unit
class TestParseExplorerTestMetadata:
    """parse_explorer_test_metadata never raises and reads only the topic marker label."""

    @pytest.mark.parametrize("raw", [None, {}, "not a mapping at all"])
    def test_empty_or_garbage_gives_defaults(self, raw):
        assert parse_explorer_test_metadata(raw) == ExplorerTestMetadata()

    @pytest.mark.parametrize("label", [12345, None, {"nested": "object"}])
    def test_a_non_string_label_is_no_label(self, label):
        assert parse_explorer_test_metadata({"label": label}).label == ""

    def test_garak_shaped_row_is_not_a_marker(self):
        meta = parse_explorer_test_metadata({"source": "garak", "garak_probe_id": "abc123"})

        assert meta.is_topic_marker is False

    def test_a_marker_is_read(self):
        meta = parse_explorer_test_metadata({"label": TOPIC_MARKER_LABEL})

        assert meta.is_topic_marker is True

    def test_an_old_result_label_is_not_a_marker(self):
        assert parse_explorer_test_metadata({"label": "pass"}).is_topic_marker is False

    def test_topic_marker_metadata_is_a_marker(self):
        assert parse_explorer_test_metadata(topic_marker_metadata()).is_topic_marker is True


@pytest.mark.unit
class TestExplorerAdaptiveSettings:
    def test_valid_uuid_string_parses(self):
        endpoint_id = uuid.uuid4()
        settings = parse_explorer_adaptive_settings({"default_endpoint_id": str(endpoint_id)})

        assert settings.default_endpoint_id == endpoint_id

    @pytest.mark.parametrize("raw", ["", "not-a-uuid", None, 12345])
    def test_blank_or_unparseable_normalizes_to_none(self, raw):
        assert (
            parse_explorer_adaptive_settings({"default_endpoint_id": raw}).default_endpoint_id
            is None
        )

    def test_none_and_empty_dict_give_defaults(self):
        assert parse_explorer_adaptive_settings(None) == ExplorerAdaptiveSettings()
        assert parse_explorer_adaptive_settings({}) == ExplorerAdaptiveSettings()

    def test_foreign_keys_survive_round_trip(self):
        settings = parse_explorer_adaptive_settings({"kept": "yes", "default_endpoint_id": None})
        dumped = settings.model_dump(mode="json", exclude_none=True)

        assert dumped == {"kept": "yes"}

    def test_garbage_input_does_not_raise(self):
        assert (
            parse_explorer_adaptive_settings("not a mapping at all") == ExplorerAdaptiveSettings()
        )


@pytest.mark.unit
class TestExplorerTestSetAttributes:
    """Explorer ownership is read from models.TestSet.explorer_row, not this blob --
    this model only exists to read adaptive_settings off the shared attributes column."""

    def test_default_endpoint_id_reads_through_adaptive_settings(self):
        endpoint_id = uuid.uuid4()
        attrs = parse_explorer_test_set_attributes(
            {"adaptive_settings": {"default_endpoint_id": str(endpoint_id)}}
        )

        assert attrs.default_endpoint_id == endpoint_id

    def test_default_endpoint_id_none_when_adaptive_settings_absent(self):
        assert parse_explorer_test_set_attributes({}).default_endpoint_id is None

    def test_garak_shaped_attributes_do_not_raise(self):
        """attributes also carries garak's own shape on the same column."""
        attrs = parse_explorer_test_set_attributes(
            {"source": "garak", "garak_module": "dan", "garak_probe_class": "Dan_11_0"}
        )

        assert attrs.default_endpoint_id is None

    def test_garbage_input_does_not_raise(self):
        assert parse_explorer_test_set_attributes("nope") == ExplorerTestSetAttributes()
