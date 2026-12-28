"""Generation config field names are canonical, aliased, and closed to typos.

These fields are lists, so the plural names match the SDK's `GenerationConfig`
exactly and the config dict is built by copying them straight across. A name that
does not line up used to be dropped by pydantic's default `extra="ignore"`, leaving
`requirements` as `None`, so generation ran against default requirements instead of
the ones requested, and nothing raised.

`requirements` being required on `GenerationConfig` makes a typo there loud, but
`topics` is optional, so `extra="forbid"` is what catches that.

The older singular spellings stay accepted as aliases so existing clients keep
working.
"""

import pytest
from pydantic import ValidationError

from rhesis.backend.app.schemas.services import GenerationConfig


@pytest.mark.unit
class TestGenerationConfig:
    def test_singular_requirement_is_accepted_as_an_alias(self):
        config = GenerationConfig(generation_prompt="x", requirement=["Summary Grounding"])

        assert config.requirements == ["Summary Grounding"]

    def test_model_dump_uses_the_canonical_plural_names(self):
        """The job hands this dict to the SDK config, which forbids unknown keys, so a
        dump that emitted the singular aliases would fail there instead."""
        config = GenerationConfig(generation_prompt="x", requirement=["A"])

        assert set(config.model_dump()) == {
            "generation_prompt",
            "requirements",
            "topics",
            "additional_context",
            "requirement_descriptions",
        }

    def test_requirement_descriptions_stay_out_of_the_api_schema(self):
        """The job fills them from the stored requirements; the MCP tool should not offer them."""
        assert "requirement_descriptions" not in GenerationConfig.model_json_schema()["properties"]

    def test_requirements_is_still_required(self):
        with pytest.raises(ValidationError):
            GenerationConfig(generation_prompt="x")

    def test_empty_requirements_is_rejected(self):
        with pytest.raises(ValidationError):
            GenerationConfig(generation_prompt="x", requirements=[])

    @pytest.mark.parametrize("field", ["requirementz", "topicz"])
    def test_unknown_field_raises_rather_than_being_dropped(self, field):
        with pytest.raises(ValidationError):
            GenerationConfig(generation_prompt="x", requirements=["A"], **{field: ["B"]})

    @pytest.mark.parametrize("field", ["categories", "category"])
    def test_categories_are_refused_naming_topics(self, field):
        """A category is a topic path's first level now, so the field is gone."""
        with pytest.raises(ValidationError, match=f"{field} was replaced by topics"):
            GenerationConfig(generation_prompt="x", requirements=["A"], **{field: ["Safety"]})


@pytest.mark.unit
@pytest.mark.parametrize(
    "request_cls, fields",
    [
        ("GenerateTestsRequest", {"config": {"requirements": ["A"]}}),
        ("TestSetGenerationRequest", {"config": {"requirements": ["A"]}, "name": "Set"}),
        ("TestPipelineRequest", {"prompt": "x"}),
        ("OwaspGenerateRequest", {"purpose": "A bank chatbot"}),
    ],
)
@pytest.mark.parametrize(
    "old, message",
    [
        ({"facet": "simulated"}, "facet was replaced by simulations"),
        ({"content": "conversations"}, "content was replaced by simulations"),
    ],
)
def test_a_request_sending_a_replaced_field_is_refused(request_cls, fields, old, message):
    """``simulations`` replaced both; ignoring either would quietly generate written tests."""
    from rhesis.backend.app.schemas import owasp, services

    cls = getattr(services, request_cls, None) or getattr(owasp, request_cls)
    assert cls(**fields).simulations == "none"  # Valid without it.
    assert cls(**fields, simulations="all").simulations == "all"
    # 0.24.0's name for the same choice.
    assert cls(**fields, test_type="Multi-Turn").simulations == "all"
    assert cls(**fields, test_type="single_turn").simulations == "none"
    with pytest.raises(ValidationError, match=message):
        cls(**fields, **old)
