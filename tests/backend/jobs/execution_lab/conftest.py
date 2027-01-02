import uuid

import pytest

from rhesis.backend.app import models
from tests.backend.fixtures.database import AdminSessionLocal
from tests.backend.jobs.execution_lab.lab import FakeEndpoint, Lab


@pytest.fixture
def lab(real_commit_test_db, authenticated_user_id, monkeypatch):
    """An organization of its own, committed, so worker threads see its rows."""
    monkeypatch.setenv("OUTBOUND_ALLOW_PRIVATE_NETWORKS", "true")
    # A developer's own .env would win over what a test asks for.
    monkeypatch.delenv("BATCH_CONCURRENCY", raising=False)
    monkeypatch.delenv("RECOVERY_ROUNDS", raising=False)
    admin = AdminSessionLocal()
    try:
        org = models.Organization(name=f"lab-{uuid.uuid4().hex[:8]}")
        admin.add(org)
        admin.flush()
        project = models.Project(name="lab", organization_id=org.id, user_id=authenticated_user_id)
        admin.add(project)
        admin.commit()
        org_id, project_id = str(org.id), str(project.id)
    finally:
        admin.close()
    real_commit_test_db.info["_owned_org_ids"].append(org_id)
    endpoint = FakeEndpoint()
    lab = Lab(org_id, authenticated_user_id, project_id, endpoint)
    lab.add_endpoint()
    yield lab
    endpoint.close()


@pytest.fixture(autouse=True)
def forbid_implicit_lazy_loads():
    """Off here: a worker reads ``TestSet.tests`` lazily, and the lab runs what a worker runs."""
