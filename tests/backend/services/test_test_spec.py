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
        assert (
            spec_from_payload(
                {"topic": "a"}, build_spec(messages=[{"role": "user", "content": "a"}])
            )
            is None
        )

    def test_create_without_shape_breaks_the_rules(self):
        with pytest.raises(SpecError):
            spec_from_payload({"topic": "a"})

    def test_left_out_fields_keep_their_stored_value(self):
        existing = build_spec(
            messages=[{"role": "user", "content": "Kept"}], simulation={"goal": "g"}
        )

        spec = spec_from_payload({"simulation": {"goal": "h"}}, existing)

        assert spec.messages[0].content == "Kept"
        assert spec.simulation.goal == "h"

    def test_null_clears_a_simulation(self):
        existing = build_spec(messages=[{"role": "user", "content": "a"}], simulation={"goal": "g"})

        spec = spec_from_payload({"simulation": None}, existing)

        assert spec.simulation is None

    def test_metric_resent_without_id_keeps_its_id(self):
        existing = build_spec(
            messages=[{"role": "user", "content": "a"}],
            metrics=[{"name": "Own", "class_name": "NumericJudge"}],
        )

        spec = spec_from_payload(
            {"metrics": [TestMetric(name="own", class_name="NumericJudge")]}, existing
        )

        assert spec.metrics[0].id == existing.metrics[0].id


@pytest.mark.unit
class TestReleasedFields:
    SCHEMAS = [schemas.TestCreate, schemas.TestUpdate, schemas.TestBulkCreate, schemas.TestData]
    MESSAGES = {"messages": [{"role": "user", "content": "a"}]}

    @pytest.mark.parametrize("schema", SCHEMAS)
    def test_a_released_test_is_read(self, schema):
        test = schema(prompt={"content": "a"}, test_type="Single-Turn", category="C", topic="T")

        assert test.messages[0].content == "a"
        assert test.topic == "C › T"

    @pytest.mark.parametrize("schema", SCHEMAS)
    @pytest.mark.parametrize(
        "field, replacement",
        [
            ("prompt_id", "messages"),
            ("category_id", "topic"),
            ("priority", "tags"),
            ("turns", "messages"),
        ],
    )
    def test_what_cannot_be_read_names_its_replacement(self, schema, field, replacement):
        with pytest.raises(ValidationError, match=f"{field} was replaced by {replacement}"):
            schema(**self.MESSAGES, **{field: "x"})

    @pytest.mark.parametrize("schema", SCHEMAS)
    def test_an_old_field_sent_as_null_says_nothing(self, schema):
        old = dict.fromkeys(("prompt", "prompt_id", "test_type", "test_configuration", "category"))
        assert schema(**self.MESSAGES, **old).messages[0].content == "a"

    def test_inline_execution_reads_them_too(self):
        request = schemas.TestExecuteRequest(
            endpoint_id="5c6f4d8e-7a59-4c1e-9b7f-2d3c4b5a6f70",
            test_configuration={"goal": "g"},
        )
        assert request.simulation.goal == "g"
