"""A test's own metric gets its judge model resolved like a project metric's."""

import uuid

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.models.enums import ModelType
from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup
from rhesis.backend.metrics.metric_config import config_of_test_metric


@pytest.fixture
def judge_model(test_db, test_org_id, authenticated_user_id):
    provider = get_or_create_type_lookup(
        db=test_db,
        type_name="ProviderType",
        type_value="openai",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        commit=False,
    )
    model = models.Model(
        name="Judge",
        model_name="gpt-4o",
        model_type=ModelType.LANGUAGE.value,
        key="sk-own-key",
        provider_type_id=provider.id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
        owner_id=authenticated_user_id,
    )
    test_db.add(model)
    test_db.flush()
    return model


def _test_metric(**parameters):
    return {
        "id": str(uuid.uuid4()),
        "name": "Politeness",
        "class_name": "NumericJudge",
        "evaluation_prompt": "Is the reply polite?",
        "parameters": parameters,
    }


@pytest.mark.integration
class TestConfigOfTestMetric:
    def test_the_chosen_model_is_resolved(self, test_db, test_org_id, judge_model):
        metric = _test_metric(model_id=str(judge_model.id), judge_input="trace")

        config = config_of_test_metric(metric, test_db, test_org_id)

        assert config.id == metric["id"]
        assert config.parameters == {
            "model_id": str(judge_model.id),
            "judge_input": "trace",
            "provider": "openai",
            "model": "gpt-4o",
        }

    def test_another_organizations_model_is_not_resolved(self, test_db, judge_model):
        metric = _test_metric(model_id=str(judge_model.id))

        config = config_of_test_metric(metric, test_db, str(uuid.uuid4()))

        assert config.parameters == {"model_id": str(judge_model.id)}

    def test_no_model_leaves_the_default_judge(self, test_db, test_org_id):
        config = config_of_test_metric(_test_metric(), test_db, test_org_id)

        assert "provider" not in (config.parameters or {})

    def test_an_invalid_model_id_leaves_the_default_judge(self, test_db, test_org_id):
        config = config_of_test_metric(_test_metric(model_id="not-a-uuid"), test_db, test_org_id)

        assert "provider" not in (config.parameters or {})
