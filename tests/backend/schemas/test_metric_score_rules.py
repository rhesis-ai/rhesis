"""The score-field rules a metric must meet to be saved, and the SDK's copy of them.

``check_score_fields`` backs ``MetricCreate`` and ``MetricUpdate``; the SDK's
``GeneratedMetric`` mirrors it so a generated metric always saves. The parity test
below is what keeps the two from drifting apart.
"""

import pytest
from pydantic import ValidationError

from rhesis.backend.app.schemas.metric import MetricCreate, MetricUpdate
from rhesis.backend.app.schemas.metric_types import check_score_fields
from rhesis.sdk.metrics import Metric
from rhesis.sdk.metrics.synthesizer import GeneratedMetric
from rhesis.sdk.metrics.utils import metric_push_body

NUMERIC = {
    "score_type": "numeric",
    "min_score": 0.0,
    "max_score": 1.0,
    "threshold": 0.5,
    "threshold_operator": ">=",
    "categories": None,
    "passing_categories": None,
}
CATEGORICAL = {
    "score_type": "categorical",
    "min_score": None,
    "max_score": None,
    "threshold": None,
    "threshold_operator": None,
    "categories": ["Pass", "Fail"],
    "passing_categories": ["Pass"],
}

VALID = [NUMERIC, CATEGORICAL]
INVALID = [
    {**NUMERIC, "max_score": None},
    {**NUMERIC, "min_score": 1.0, "max_score": 1.0},
    {**NUMERIC, "min_score": 5.0, "max_score": 1.0},
    {**NUMERIC, "threshold": 1.5},
    {**NUMERIC, "threshold": -0.1},
    {**CATEGORICAL, "categories": ["Pass"]},
    {**CATEGORICAL, "passing_categories": []},
    {**CATEGORICAL, "passing_categories": ["pass"]},
]

#: Refused by ``MetricCreate``, beside ``check_score_fields``.
INVALID_ON_CREATE = [
    {**CATEGORICAL, "categories": ["Pass", "Fail", "Pass"]},
    {**CATEGORICAL, "categories": ["Pass", "Fail", " pass"]},
    {**CATEGORICAL, "categories": ["Pass", "Fail", " "]},
    {**CATEGORICAL, "name": ""},
    {**NUMERIC, "name": "  "},
]

_TEXT = {
    "name": "Language",
    "description": "Checks the language.",
    "evaluation_prompt": "Judge it.",
    "evaluation_steps": "Step 1:\nRead it.",
    "reasoning": "Quote it.",
    "explanation": "A fail means the wrong language.",
}


def _score_args(fields: dict) -> dict:
    return {k: v for k, v in fields.items() if k not in ("score_type", "threshold_operator")}


@pytest.mark.unit
class TestCheckScoreFields:
    @pytest.mark.parametrize("fields", VALID)
    def test_a_complete_metric_passes(self, fields):
        check_score_fields(fields["score_type"], **_score_args(fields))

    @pytest.mark.parametrize("fields", INVALID)
    def test_a_metric_the_rules_refuse(self, fields):
        with pytest.raises(ValueError):
            check_score_fields(fields["score_type"], **_score_args(fields))

    def test_an_update_needs_only_what_it_sends(self):
        check_score_fields(
            None,
            min_score=None,
            max_score=None,
            threshold=0.9,
            categories=None,
            passing_categories=None,
            partial=True,
        )

    def test_an_update_that_sends_both_bounds_is_checked(self):
        with pytest.raises(ValueError, match="min_score must be below max_score"):
            check_score_fields(
                None,
                min_score=2.0,
                max_score=1.0,
                threshold=None,
                categories=None,
                passing_categories=None,
                partial=True,
            )


@pytest.mark.unit
class TestSchemasApplyTheRules:
    def test_create_refuses_a_threshold_outside_the_range(self):
        with pytest.raises(ValidationError, match="threshold must lie between"):
            MetricCreate(**_TEXT, **{**NUMERIC, "threshold": 2.0})

    def test_create_refuses_a_passing_category_that_is_not_a_category(self):
        with pytest.raises(ValidationError, match="passing_categories must be among"):
            MetricCreate(**_TEXT, **{**CATEGORICAL, "passing_categories": ["pass"]})

    def test_update_refuses_categories_it_sends_that_do_not_fit(self):
        with pytest.raises(ValidationError, match="passing_categories must be among"):
            MetricUpdate(categories=["Pass", "Fail"], passing_categories=["Maybe"])

    def test_update_refuses_an_empty_name(self):
        with pytest.raises(ValidationError, match="name can't be empty"):
            MetricUpdate(name=" ")
        assert MetricUpdate(description="No name sent").name is None

    def test_update_of_one_field_is_not_checked_against_the_rest(self):
        assert MetricUpdate(threshold=0.9).threshold == 0.9


@pytest.mark.unit
class TestTheSdkMirrorsTheRules:
    @pytest.mark.parametrize("fields", VALID + INVALID + INVALID_ON_CREATE)
    def test_generated_metric_agrees_with_the_save_rules(self, fields):
        fields = {**_TEXT, **fields}
        try:
            MetricCreate(**fields)
            saves = True
        except ValidationError:
            saves = False
        assert saves == (fields in [{**_TEXT, **valid} for valid in VALID])
        try:
            GeneratedMetric(**fields)
            generated = True
        except ValidationError:
            generated = False

        assert generated == saves


_JUDGE = {"name": "Clarity", "evaluation_prompt": "Is it clear?"}
_BY_CATEGORY = {**_JUDGE, "categories": ["clear", "unclear"], "passing_categories": ["clear"]}
_BY_SCORE = {**_JUDGE, "min_score": 0, "max_score": 10, "threshold": 5}
_TARGETS = [
    {"on": "conversation"},
    {"on": "run"},
    {"on": "tool_call", "name": "x", "aggregate": "share", "min_share": 0.5},
    {"on": "span", "where": [{"field": "status", "op": "==", "value": "ok"}]},
]
_BAD_TARGETS = [
    {"on": "tool_cal"},
    {"on": "conversation", "name": "x"},
    {"on": "tool_call", "aggregate": "share", "min_share": 90},
    {"on": "span"},
    {"on": "span", "where": [{"field": "status", "op": "~", "value": "ok"}]},
]


@pytest.mark.unit
class TestTheSdksMetricFollowsTheseRules:
    """``Metric(...)`` checks before saving what the API checks on saving."""

    @pytest.mark.parametrize(
        "settings",
        [
            _BY_CATEGORY,
            {**_BY_CATEGORY, "judge_input": "trace", "trace_text_max_chars": 5000},
            _BY_SCORE,
            {**_JUDGE, "threshold": 0.7},
            {**_BY_CATEGORY, "requires_ground_truth": True},
            {**_BY_SCORE, "requires_ground_truth": True, "target": {"on": "run"}},
            *({**_BY_SCORE, "threshold_operator": op} for op in ("=", "!=", "<", ">", "<=", ">=")),
            *({**_BY_CATEGORY, "target": target} for target in _TARGETS),
            *({**_BY_SCORE, "target": target} for target in _TARGETS),
        ],
    )
    def test_what_it_creates_can_be_saved(self, settings):
        metric = Metric(**settings)
        body = metric_push_body(metric.config, updating=False)
        saved = MetricCreate(**body)
        assert saved.ground_truth_required is settings.get("requires_ground_truth", False)
        assert saved.config["target"] == (settings.get("target") or {"on": "turn"})

    @pytest.mark.parametrize(
        "settings",
        [
            {**_BY_CATEGORY, "categories": ["clear"]},
            {**_BY_CATEGORY, "passing_categories": ["Clear"]},
            {**_BY_SCORE, "threshold": 11},
            {**_BY_SCORE, "min_score": 10},
            {**_BY_SCORE, "requires_ground_truth": True, "target": {"on": "conversation"}},
            {**_BY_SCORE, "requires_ground_truth": True, "target": {"on": "tool_call"}},
            {**_BY_SCORE, "threshold_operator": "=>"},
            {**_BY_CATEGORY, "judge_input": "traces"},
            {**_BY_CATEGORY, "judge_input": "trace", "trace_text_max_chars": 5},
            *({**_BY_CATEGORY, "target": target} for target in _BAD_TARGETS),
        ],
    )
    def test_what_the_api_refuses_it_refuses_first(self, settings):
        fields = dict(settings)
        fields["score_type"] = "categorical" if "categories" in settings else "numeric"
        fields["ground_truth_required"] = fields.pop("requires_ground_truth", False)
        fields["config"] = {
            key: fields.pop(key)
            for key in ("target", "judge_input", "trace_text_max_chars")
            if key in fields
        }
        with pytest.raises(ValidationError):
            MetricCreate(**fields)
        with pytest.raises(ValueError, match="can't be created"):
            Metric(**settings)
