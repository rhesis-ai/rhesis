"""The spec service reads a test payload as a ``TestSpec``; write schemas refuse the old
test shape's fields with a message naming what replaced each."""

import pytest
from pydantic import ValidationError

from rhesis.backend.app import schemas
from rhesis.backend.app.services.test_spec import SpecError, build_spec, spec_from_payload
from rhesis.sdk.spec import TestMetric


@pytest.mark.unit
class TestSpecFromPayload:
    def test_update_without_shape_is_none(self):
        assert spec_from_payload({"topic": "a"}, build_spec(turns=[{"input": "a"}])) is None

    def test_create_without_shape_breaks_the_rules(self):
        with pytest.raises(SpecError):
            spec_from_payload({"topic": "a"})

    def test_left_out_fields_keep_their_stored_value(self):
        existing = build_spec(turns=[{"input": "Kept"}], simulation={}, expect={"goal": "g"})

        spec = spec_from_payload({"expect": {"goal": "h"}}, existing)

        assert spec.turns[0].input == "Kept"
        assert spec.simulation is not None
        assert spec.expect.goal == "h"

    def test_null_clears_a_simulation(self):
        existing = build_spec(turns=[{"input": "a"}], simulation={}, expect={"goal": "g"})

        spec = spec_from_payload({"simulation": None, "expect": None}, existing)

        assert spec.simulation is None
        assert spec.expect.goal is None

    def test_metric_resent_without_id_keeps_its_id(self):
        existing = build_spec(
            turns=[{"input": "a"}], metrics=[{"name": "Own", "class_name": "NumericJudge"}]
        )

        spec = spec_from_payload(
            {"metrics": [TestMetric(name="own", class_name="NumericJudge")]}, existing
        )

        assert spec.metrics[0].id == existing.metrics[0].id


@pytest.mark.unit
class TestOldFieldsAreRefused:
    @pytest.mark.parametrize(
        "schema",
        [
            schemas.TestCreate,
            schemas.TestUpdate,
            schemas.TestBulkCreate,
            schemas.TestData,
        ],
    )
    @pytest.mark.parametrize(
        "field, replacement",
        [
            ("prompt", "turns"),
            ("prompt_id", "turns"),
            ("test_type", "simulation"),
            ("test_type_id", "simulation"),
            ("test_configuration", "simulation"),
            ("category", "topic"),
        ],
    )
    def test_each_old_field_names_its_replacement(self, schema, field, replacement):
        with pytest.raises(ValidationError, match=f"{field} was replaced by {replacement}"):
            schema(**{"turns": [{"input": "a"}], field: None})

    def test_every_old_field_sent_is_named(self):
        with pytest.raises(ValidationError) as error:
            schemas.TestCreate(prompt={"content": "a"}, test_type="Single-Turn")

        assert "prompt was replaced" in str(error.value)
        assert "test_type was replaced" in str(error.value)

    def test_inline_execution_refuses_them_too(self):
        with pytest.raises(ValidationError, match="test_configuration was replaced"):
            schemas.TestExecuteRequest(
                endpoint_id="5c6f4d8e-7a59-4c1e-9b7f-2d3c4b5a6f70",
                test_configuration={"goal": "g"},
            )
