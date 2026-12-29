"""Every test shape comes back whole from an export and an import: the platform's own CSV,
and the SDK's CSV, JSON and JSONL files."""

from unittest.mock import patch

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.services.file_import.service import ImportService
from rhesis.backend.app.services.file_import.storage import ImportSessionStore
from rhesis.backend.app.services.file_import.validators import RowIssue
from rhesis.backend.app.services.test_set import bulk_create_test_set
from rhesis.backend.app.services.test_set_export import export_test_set_csv
from rhesis.backend.app.services.test_spec import stored_spec
from rhesis.sdk.entities.records import record_of
from rhesis.sdk.entities.test import Test
from rhesis.sdk.entities.test_set import TestSet
from rhesis.sdk.spec import TestSpec
from rhesis.sdk.spec.examples import EXAMPLES

TOPIC = "Examples › Shapes"
REQUIREMENT = "Round trips"
SDK_FORMATS = ("csv", "json", "jsonl")


@pytest.fixture(autouse=True)
def clear_sessions(tmp_path):
    ImportSessionStore._sessions.clear()
    with patch("rhesis.backend.app.services.file_import.storage._SESSION_DIR", str(tmp_path)):
        yield
    ImportSessionStore._sessions.clear()


def _labelled(name: str) -> Test:
    spec = EXAMPLES[name]()
    return Test(
        topic=TOPIC,
        requirement=REQUIREMENT,
        language_code="fr",
        metadata={"source": name},
        messages=spec.messages,
        simulation=spec.simulation,
        expect=spec.expect,
        metrics=spec.metrics,
    )


def _expected(name: str, csv: bool) -> TestSpec:
    """The example as it comes back: without its messages' files, which belong to the exported
    test, and from a CSV row without the contract, which the first run derives again."""
    spec = EXAMPLES[name]()
    spec.messages = [message.model_copy(update={"files": []}) for message in spec.messages]
    if csv and spec.simulation is not None:
        spec.simulation = spec.simulation.model_copy(update={"contract": None})
    return spec


def _import(db, org_id, user_id, content: bytes, filename: str):
    analyzed = ImportService.analyze(
        file_bytes=content, filename=filename, user_id=user_id, organization_id=org_id
    )
    import_id = analyzed["import_id"]
    ImportService.parse(import_id, analyzed["suggested_mapping"], user_id=user_id)
    session = ImportSessionStore.get_session(import_id, user_id=user_id)
    errors, warnings = session.row_errors, session.row_warnings
    test_set = ImportService.confirm(import_id, db, org_id, user_id)
    return db, test_set, errors, warnings


def _check(name, db, test_set, errors, warnings, csv):
    assert errors == [[]]
    (test,) = test_set.tests
    assert stored_spec(test) == _expected(name, csv)
    topic = db.get(models.Topic, test.topic_id)
    requirement = db.get(models.Requirement, test.requirement_id)
    assert (topic.name, requirement.name) == (TOPIC, REQUIREMENT)
    assert (test.language_code, test.test_metadata) == ("fr", {"source": name})
    files_warned = [w for w in warnings[0] if w["type"] == RowIssue.MESSAGE_FILES.value]
    assert bool(files_warned) == any(message.files for message in EXAMPLES[name]().messages)
    assert [w for w in warnings[0] if w not in files_warned] == []


@pytest.mark.integration
@pytest.mark.parametrize("name", EXAMPLES)
def test_a_platform_export_imports_back(name, test_db, test_org_id, authenticated_user_id):
    original = bulk_create_test_set(
        db=test_db,
        test_set_data={"name": "Original", "tests": [record_of(_labelled(name))]},
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    exported = export_test_set_csv(test_db, original.id, test_org_id)

    imported = _import(
        test_db, test_org_id, authenticated_user_id, exported.encode("utf-8"), "export.csv"
    )

    _check(name, *imported, csv=True)


@pytest.mark.integration
@pytest.mark.parametrize("fmt", SDK_FORMATS)
@pytest.mark.parametrize("name", EXAMPLES)
def test_an_sdk_file_imports(name, fmt, tmp_path, test_db, test_org_id, authenticated_user_id):
    path = tmp_path / f"tests.{fmt}"
    getattr(TestSet(name="SDK", tests=[_labelled(name)]), f"to_{fmt}")(path)

    imported = _import(test_db, test_org_id, authenticated_user_id, path.read_bytes(), path.name)

    _check(name, *imported, csv=fmt == "csv")
