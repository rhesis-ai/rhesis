"""``_attach_tests_to_existing_test_set`` merges a job's extra metadata into the set's."""

from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.models.enums import TestOrigin


def _make_sdk_test_set():
    ts = MagicMock()
    ts.description = "Auto-generated"
    ts.short_description = "Short"
    ts.tests = [
        {
            "messages": [{"role": "user", "content": "hello"}],
            "language_code": "en",
            "requirement": "Harmful",
            "topic": "Security/Injection",
            "origin": "document",
            "metadata": {"generated_by": "ConfigSynthesizer", "additional_info": {}},
        }
    ]
    return ts


def _attach(db, org_id, user_id, extra_metadata):
    from rhesis.backend.jobs.test_set import _attach_tests_to_existing_test_set

    test_set = models.TestSet(name="Pre-created", organization_id=org_id, user_id=user_id)
    db.add(test_set)
    db.commit()

    @contextmanager
    def session():
        yield db

    task = MagicMock()
    task.get_db_session = session
    result = _attach_tests_to_existing_test_set(
        task,
        _make_sdk_test_set(),
        test_set_id=str(test_set.id),
        org_id=org_id,
        user_id=user_id,
        extra_metadata=extra_metadata,
    )
    return result.attributes["metadata"]


@pytest.mark.unit
class TestAttachMetadataMerge:
    def test_extra_metadata_merged_into_test_set(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        extra = {"source": "garak_dynamic", "garak_tags": ["owasp:llm01"]}
        metadata = _attach(test_db, test_org_id, authenticated_user_id, extra)

        assert metadata["source"] == "garak_dynamic"
        assert metadata["garak_tags"] == ["owasp:llm01"]
        assert metadata["generation"]["status"] == "completed"

    def test_extra_metadata_overrides_computed_keys(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        metadata = _attach(test_db, test_org_id, authenticated_user_id, {"total_tests": 99})
        assert metadata["total_tests"] == 99

    def test_none_extra_metadata_is_safe(
        self, test_db: Session, test_org_id: str, authenticated_user_id: str
    ):
        metadata = _attach(test_db, test_org_id, authenticated_user_id, None)
        assert metadata["total_tests"] == 1


def _origins(db, org_id):
    rows = db.query(models.Test.origin).filter(
        models.Test.organization_id == org_id, models.Test.deleted_at.is_(None)
    )
    return {origin for (origin,) in rows}


@pytest.mark.unit
@pytest.mark.parametrize(
    "extra, expected",
    [({"garak_is_dynamic": True}, TestOrigin.PROBE), (None, TestOrigin.DOCUMENT)],
)
def test_a_dynamic_garak_set_overrides_each_tests_origin(
    test_db: Session, test_org_id: str, authenticated_user_id: str, extra, expected
):
    _attach(test_db, test_org_id, authenticated_user_id, extra)
    assert _origins(test_db, test_org_id) == {expected}
