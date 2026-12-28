"""Integration tests for :func:`~rhesis.backend.app.auth.quota_gates.require_quota`.

Goes through the real app and a real gated route (`POST /projects/`) rather
than a mocked-dependency mini-app, unlike `ee/licensing/test_feature_gates.py`
-- `require_quota` reads the FORCE-RLS'd `usage` table (for flow resources)
and a live `COUNT(*)` (for stock resources), and its own module docstring
explains why a GUC-less session would silently never block anyone. Only a
real tenant-scoped session (what `authenticated_client` gives us) exercises
that path honestly.

The org's real license/tier is irrelevant here: every test installs a fixed
`QuotaPolicy` directly via `QuotaRegistry`, the same technique
`test_quota_enforcement.py` uses, so these don't depend on which tier config
file happens to be active in the environment (`RHESIS_TIER_CONFIG` can point
anywhere -- see `tier_config.dev.yaml` for local low-limit testing).
"""

from __future__ import annotations

import pytest
from fastapi import Response, status
from fastapi.testclient import TestClient

from rhesis.backend.app.auth.quota_gates import (
    QUOTA_WARNING_HEADER,
    require_backstop,
    require_quota,
)
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.quota import OveragePolicy, QuotaPolicy, QuotaRegistry, QuotaResource
from rhesis.backend.app.services.usage import count_org_projects, count_org_seats, increment_usage


class _FixedPolicyProvider:
    def __init__(self, policy: QuotaPolicy):
        self._policy = policy

    def get_policy(self, org=None) -> QuotaPolicy:
        return self._policy


@pytest.fixture
def clean_registry():
    saved_provider = QuotaRegistry._provider
    QuotaRegistry.reset()
    yield
    QuotaRegistry._provider = saved_provider


def _install(policy: QuotaPolicy) -> None:
    QuotaRegistry.set_quota_provider(_FixedPolicyProvider(policy))


def _project_payload() -> dict:
    import time

    return {"name": f"quota-gate-test-project-{int(time.time() * 1_000_000) % 1_000_000}"}


@pytest.fixture
def authenticated_org(test_db, test_org_id) -> Organization:
    return test_db.query(Organization).filter(Organization.id == test_org_id).one()


class TestRequireQuotaStockResource:
    """`POST /projects/` is gated on `QuotaResource.PROJECTS`, a stock (live
    COUNT) resource -- no accrual lag, so "already at the limit" is exactly
    "the next create is blocked".

    Both limits are derived from the org's *actual* project count rather than
    hardcoded. An earlier version used a fixed limit of 0 to block and 1,000
    to allow, which passed with the stock counters stubbed to return 0 --
    i.e. it proved nothing about whether the live count was ever read. Here a
    wrong count moves the boundary and both tests fail.
    """

    def test_one_below_the_limit_succeeds(
        self, authenticated_client: TestClient, test_db, test_org_id, clean_registry
    ):
        existing = count_org_projects(test_db, test_org_id)
        _install(
            QuotaPolicy(limits={QuotaResource.PROJECTS: existing + 1}, overage=OveragePolicy.HARD)
        )

        response = authenticated_client.post("/projects/", json=_project_payload())

        assert response.status_code == status.HTTP_200_OK

    def test_at_the_limit_returns_402(
        self, authenticated_client: TestClient, test_db, test_org_id, clean_registry
    ):
        test_db.add(Project(name="quota-gate-existing-project", organization_id=test_org_id))
        test_db.commit()
        existing = count_org_projects(test_db, test_org_id)
        assert existing >= 1, "fixture should leave at least the project just created"
        _install(QuotaPolicy(limits={QuotaResource.PROJECTS: existing}, overage=OveragePolicy.HARD))

        response = authenticated_client.post("/projects/", json=_project_payload())

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED
        body = response.json()
        assert body["error"] == "quota_exceeded"
        assert body["resource"] == QuotaResource.PROJECTS.value
        assert body["limit"] == existing
        # The live count really was read, not defaulted to 0.
        assert body["used"] == existing


class TestSeatGateOnUserInvite:
    """`POST /users/` is the one gated route wrapped by
    `@handle_database_exceptions`, whose bare `except Exception` rewrites
    anything raised out of the route body into a 500.

    The gate survives that only because it runs as a `Depends()` -- FastAPI
    resolves dependencies before calling the decorated function, so
    `QuotaExceededError` never passes through the decorator and reaches the
    global 402 handler intact. Nothing else in the suite covers that, and
    reordering the decorator or inlining the check into the body would break
    it silently, so it is pinned here.
    """

    def test_at_the_seat_limit_returns_402(
        self, authenticated_client: TestClient, test_db, test_org_id, clean_registry
    ):
        existing = count_org_seats(test_db, test_org_id)
        _install(QuotaPolicy(limits={QuotaResource.SEATS: existing}, overage=OveragePolicy.HARD))

        response = authenticated_client.post(
            "/users/", json={"email": "quota-gate-invitee@example.com"}
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["error"] == "quota_exceeded"
        assert body["resource"] == QuotaResource.SEATS.value
        assert body["used"] == existing

    def test_under_the_seat_limit_is_not_blocked_by_quota(
        self, authenticated_client: TestClient, test_db, test_org_id, clean_registry
    ):
        """Only asserts the quota gate did not fire -- the invite itself can
        still fail on email deliverability, which is not this gate's business."""
        existing = count_org_seats(test_db, test_org_id)
        _install(
            QuotaPolicy(limits={QuotaResource.SEATS: existing + 1}, overage=OveragePolicy.HARD)
        )

        response = authenticated_client.post(
            "/users/", json={"email": "quota-gate-invitee@example.com"}
        )

        assert response.status_code != status.HTTP_402_PAYMENT_REQUIRED, response.text


@pytest.fixture
def _bypass_model_validation():
    """Replace ``validate_generation_model`` with a no-op so the quota gate is the
    first dependency that can block.

    Without this, FastAPI resolves model validation before the quota gate
    (signature order), and a missing/invalid model config would return 400
    before the gate ever fires -- hiding the thing under test. The execute
    routes need nothing here: their model check runs in the handler, after
    the gate.
    """
    from rhesis.backend.app.main import app
    from rhesis.backend.app.utils.execution_validation import validate_generation_model

    app.dependency_overrides[validate_generation_model] = lambda: None
    yield
    app.dependency_overrides.pop(validate_generation_model, None)


class TestFlowResourceQuotaGate:
    """Flow resources (TEST_EXECUTIONS, TEST_GENERATION) are period-scoped
    counters read from the ``usage`` table, not live ``COUNT(*)`` queries.
    The blocking arithmetic is identical to stock resources (same
    ``enforce_quota`` call), but the read path is different -- a missing or
    un-incremented ``usage`` row means the gate reads zero and never blocks.

    These tests seed the ``usage`` table via ``increment_usage``, then hit
    a real gated route through ``authenticated_client`` and assert 402.
    Model-validation dependencies are overridden to no-ops so the quota
    gate is the one that decides the response.
    """

    def test_execute_at_the_limit_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
    ):
        limit = 10
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_EXECUTIONS: limit}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_EXECUTIONS, limit)

        response = authenticated_client.post(
            "/test_run_schedules/00000000-0000-0000-0000-000000000001/run_now"
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["error"] == "quota_exceeded"
        assert body["resource"] == QuotaResource.TEST_EXECUTIONS.value
        assert body["used"] == limit
        assert body["limit"] == limit

    @pytest.mark.parametrize(
        "path",
        [
            "/test_runs/00000000-0000-0000-0000-000000000001/run-again",
            "/test_runs/batches/00000000-0000-0000-0000-000000000001/run-again",
        ],
    )
    def test_run_again_at_the_limit_returns_402(
        self, path, authenticated_client: TestClient, test_db, test_org_id, clean_registry
    ):
        _install(QuotaPolicy(limits={QuotaResource.TEST_EXECUTIONS: 1}, overage=OveragePolicy.HARD))
        increment_usage(test_db, test_org_id, QuotaResource.TEST_EXECUTIONS, 1)

        response = authenticated_client.post(path)

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text

    def test_execute_under_the_limit_is_not_blocked(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
    ):
        """The gate passes; the route itself returns 404 (no such schedule)
        -- that's fine, we only care that the quota gate did not fire."""
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_EXECUTIONS: 100}, overage=OveragePolicy.HARD)
        )

        response = authenticated_client.post(
            "/test_run_schedules/00000000-0000-0000-0000-000000000001/run_now"
        )

        assert response.status_code != status.HTTP_402_PAYMENT_REQUIRED, response.text

    def test_generate_at_the_limit_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
    ):
        limit = 5
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: limit}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_GENERATION, limit)

        response = authenticated_client.post("/test_sets/generate", json={"num_tests": 1})

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["error"] == "quota_exceeded"
        assert body["resource"] == QuotaResource.TEST_GENERATION.value
        assert body["used"] == limit
        assert body["limit"] == limit

    def test_generate_under_the_limit_is_not_blocked(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
    ):
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )

        response = authenticated_client.post("/test_sets/generate", json={"num_tests": 1})

        assert response.status_code != status.HTTP_402_PAYMENT_REQUIRED, response.text

    def test_owasp_generate_at_the_limit_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
    ):
        """`POST /owasp/generate` accrues against the same TEST_GENERATION
        quota as the plain generator (see tasks/test_set.py's
        dispatch_accrual call in generate_and_save_owasp_test_set) and must
        be gated the same way."""
        limit = 5
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: limit}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_GENERATION, limit)

        response = authenticated_client.post(
            "/owasp/generate", json={"purpose": "Customer service chatbot", "num_tests": 1}
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["error"] == "quota_exceeded"
        assert body["resource"] == QuotaResource.TEST_GENERATION.value
        assert body["used"] == limit
        assert body["limit"] == limit

    def test_owasp_generate_under_the_limit_is_not_blocked(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
    ):
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )

        response = authenticated_client.post(
            "/owasp/generate", json={"purpose": "Customer service chatbot", "num_tests": 1}
        )

        assert response.status_code != status.HTTP_402_PAYMENT_REQUIRED, response.text

    def test_owasp_generate_reserves_the_whole_request(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
    ):
        """One unit fits, but the job would create ten: the route claims all ten
        up front, so a request bigger than what is left gets a 402."""
        from rhesis.backend.app.quota.enforcement import _read_usage

        limit = 5
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: limit}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_GENERATION, 2)
        payload = {"purpose": "Customer service chatbot"}

        too_big = authenticated_client.post("/owasp/generate", json={**payload, "num_tests": 10})
        fits = authenticated_client.post("/owasp/generate", json={**payload, "num_tests": 3})

        assert too_big.status_code == status.HTTP_402_PAYMENT_REQUIRED, too_big.text
        assert too_big.json()["requested"] == 10
        assert fits.status_code == status.HTTP_202_ACCEPTED, fits.text
        assert _read_usage(test_db, test_org_id, QuotaResource.TEST_GENERATION) == 5

    def test_test_pipeline_at_the_limit_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
    ):
        """`POST /services/generate/test_pipeline` streams the sample preview
        shown before a test set is actually created. It had no quota
        enforcement of its own, so an org already at its TEST_GENERATION
        limit could open the stream and start generating anyway."""
        limit = 5
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: limit}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_GENERATION, limit)

        response = authenticated_client.post(
            "/services/generate/test_pipeline", json={"prompt": "Test the login flow"}
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["error"] == "quota_exceeded"
        assert body["resource"] == QuotaResource.TEST_GENERATION.value
        assert body["used"] == limit
        assert body["limit"] == limit

    def test_test_pipeline_under_the_limit_is_not_blocked(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
    ):
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )

        response = authenticated_client.post(
            "/services/generate/test_pipeline", json={"prompt": "Test the login flow"}
        )

        assert response.status_code != status.HTTP_402_PAYMENT_REQUIRED, response.text

    def test_generate_tests_at_the_limit_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
    ):
        """`POST /services/generate/tests` is the non-streaming sample
        preview `handleRegenerateSample`/`handleLoadMoreSamples` call --
        it had neither a client-side check nor a require_quota gate."""
        limit = 5
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: limit}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_GENERATION, limit)

        response = authenticated_client.post(
            "/services/generate/tests",
            json={"config": {"requirements": ["Accuracy"]}, "num_tests": 1},
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["error"] == "quota_exceeded"
        assert body["resource"] == QuotaResource.TEST_GENERATION.value

    def test_generate_test_config_at_the_limit_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
    ):
        """`POST /services/generate/test_config` backs the config-only step
        of the same preview flow and was gated neither client- nor
        server-side."""
        limit = 5
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: limit}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_GENERATION, limit)

        response = authenticated_client.post(
            "/services/generate/test_config", json={"prompt": "Test the login flow"}
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["error"] == "quota_exceeded"
        assert body["resource"] == QuotaResource.TEST_GENERATION.value


def _generated_test(i: int) -> dict:
    return {
        "messages": [{"role": "user", "content": f"prompt {i}"}],
        "requirement": "Accuracy",
        "topic": "Harmless › General",
        "metadata": {"generated_by": "test"},
    }


def _generation_used(db, org_id) -> int:
    from rhesis.backend.app.models.usage import Usage
    from rhesis.backend.app.services.usage import _current_period

    db.expire_all()
    used = (
        db.query(Usage.used)
        .filter(
            Usage.organization_id == org_id,
            Usage.resource == QuotaResource.TEST_GENERATION.value,
            Usage.period_start == _current_period()[0],
        )
        .scalar()
    )
    return used or 0


@pytest.fixture
def fake_generation(monkeypatch):
    """Stub the LLM side of sync generation; returns a setter for how many tests come back."""
    from rhesis.backend.app.routers import services as services_router

    produced = {"n": 0}

    async def _generate_tests(**kwargs):
        return [_generated_test(i) for i in range(produced["n"])]

    monkeypatch.setattr(services_router, "generate_tests", _generate_tests)
    monkeypatch.setattr(services_router, "validate_model_override", lambda *a, **k: None)

    def set_produced(n: int) -> None:
        produced["n"] = n

    return set_produced


class TestSyncGenerationAccrual:
    """`POST /services/generate/tests` claims the requested number of tests up
    front and keeps only what was really generated."""

    def test_accrues_the_generated_count(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
        fake_generation,
    ):
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )
        before = _generation_used(test_db, test_org_id)
        fake_generation(4)

        response = authenticated_client.post(
            "/services/generate/tests",
            json={"config": {"requirements": ["Accuracy"]}, "num_tests": 4},
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert _generation_used(test_db, test_org_id) == before + 4

    @pytest.mark.parametrize(
        "old, message",
        [
            ({"facet": "simulated"}, "facet was replaced by simulations"),
            ({"content": "conversations"}, "content was replaced by simulations"),
        ],
    )
    def test_a_request_with_a_replaced_field_is_a_422(
        self,
        authenticated_client: TestClient,
        _bypass_model_validation,
        fake_generation,
        old,
        message,
    ):
        response = authenticated_client.post(
            "/services/generate/tests",
            json={"config": {"requirements": ["Accuracy"]}, **old},
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY, response.text
        assert message in response.text

    def test_gives_back_what_was_not_generated(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
        fake_generation,
    ):
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )
        before = _generation_used(test_db, test_org_id)
        fake_generation(1)

        response = authenticated_client.post(
            "/services/generate/tests",
            json={"config": {"requirements": ["Accuracy"]}, "num_tests": 4},
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert _generation_used(test_db, test_org_id) == before + 1

    def test_request_larger_than_what_is_left_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
        fake_generation,
    ):
        before = _generation_used(test_db, test_org_id)
        limit = before + 10
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: limit}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_GENERATION, 8)
        fake_generation(5)

        response = authenticated_client.post(
            "/services/generate/tests",
            json={"config": {"requirements": ["Accuracy"]}, "num_tests": 5},
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["requested"] == 5
        assert body["remaining"] == 2
        assert _generation_used(test_db, test_org_id) == before + 8

    def test_unlimited_accrues_without_reserving(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
        fake_generation,
        monkeypatch,
    ):
        from rhesis.backend.app.quota import enforcement

        accrued = []
        monkeypatch.setattr(
            enforcement, "dispatch_accrual", lambda org, res, amount: accrued.append(amount)
        )
        _install(QuotaPolicy(limits={QuotaResource.TEST_GENERATION: None}))
        before = _generation_used(test_db, test_org_id)
        fake_generation(3)

        response = authenticated_client.post(
            "/services/generate/tests",
            json={"config": {"requirements": ["Accuracy"]}, "num_tests": 5},
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert accrued == [3]
        assert _generation_used(test_db, test_org_id) == before


@pytest.fixture
def fake_pipeline(monkeypatch):
    """Stub the test pipeline stream with two generated tests."""
    from rhesis.backend.app.routers import services as services_router
    from rhesis.backend.app.services.streaming_utils import ndjson

    async def _stream(**kwargs):
        for i in range(2):
            yield ndjson({"type": "test", "index": i, "test": {}})
        yield ndjson({"type": "tests_done", "total": 2})
        yield ndjson({"type": "done"})

    monkeypatch.setattr(services_router, "test_generation_pipeline_stream", _stream)


class TestPipelineReservation:
    """`POST /services/generate/test_pipeline` claims `num_tests` before the
    stream starts; the claim must end up matching what was streamed even when
    the stream never runs."""

    def test_keeps_only_the_streamed_tests(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        fake_pipeline,
    ):
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )
        before = _generation_used(test_db, test_org_id)

        response = authenticated_client.post(
            "/services/generate/test_pipeline", json={"prompt": "p", "num_tests": 5}
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert _generation_used(test_db, test_org_id) == before + 2

    def test_releases_the_claim_after_the_stream_left_the_session_failed(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        monkeypatch,
    ):
        """The release runs on the request session after the pipeline, which may
        have left that session in a failed transaction."""
        from sqlalchemy import text

        from rhesis.backend.app.routers import services as services_router
        from rhesis.backend.app.services.streaming_utils import ndjson

        async def _stream(db, **kwargs):
            yield ndjson({"type": "test", "index": 0, "test": {}})
            try:
                db.execute(text("SELECT 1 / 0"))
            except Exception:
                pass  # swallowed, so the session is left needing a rollback
            yield ndjson({"type": "done"})

        monkeypatch.setattr(services_router, "test_generation_pipeline_stream", _stream)
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )
        before = _generation_used(test_db, test_org_id)

        response = authenticated_client.post(
            "/services/generate/test_pipeline", json={"prompt": "p", "num_tests": 5}
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert _generation_used(test_db, test_org_id) == before + 1

    def test_releases_the_claim_when_the_response_cannot_be_built(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        fake_pipeline,
        monkeypatch,
    ):
        from rhesis.backend.app.routers import services as services_router

        def _broken(*args, **kwargs):
            raise RuntimeError("response construction failed")

        monkeypatch.setattr(services_router, "StreamingResponse", _broken)
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )
        before = _generation_used(test_db, test_org_id)

        with pytest.raises(RuntimeError):
            authenticated_client.post(
                "/services/generate/test_pipeline", json={"prompt": "p", "num_tests": 5}
            )

        assert _generation_used(test_db, test_org_id) == before

    def test_releases_the_claim_when_the_stream_never_starts(
        self,
        test_db,
        test_org_id,
        authenticated_user_id,
        authenticated_org,
        clean_registry,
        fake_pipeline,
    ):
        import anyio

        from rhesis.backend.app.routers.services import test_pipeline_endpoint
        from rhesis.backend.app.schemas.services import TestPipelineRequest

        _install(
            QuotaPolicy(limits={QuotaResource.TEST_GENERATION: 100}, overage=OveragePolicy.HARD)
        )
        before = _generation_used(test_db, test_org_id)

        response = test_pipeline_endpoint(
            request=TestPipelineRequest(prompt="p", num_tests=5),
            db=test_db,
            tenant_context=(test_org_id, authenticated_user_id),
            current_user=None,
            _quota_gate=authenticated_org,
        )
        assert _generation_used(test_db, test_org_id) == before + 5

        # What Starlette runs after the response when the body was never iterated.
        anyio.run(response.background)
        assert _generation_used(test_db, test_org_id) == before
        anyio.run(response.background)
        assert _generation_used(test_db, test_org_id) == before


@pytest.fixture
def three_test_target(test_db, test_organization, db_user, db_status, db_endpoint, db_test_run):
    """A test set holding three tests, and ``db_test_run`` made a run of it."""
    from rhesis.backend.app.models.test import Test, test_test_set_association
    from rhesis.backend.app.models.test_result import TestResult
    from rhesis.backend.app.models.test_set import TestSet

    test_set = TestSet(
        name="quota-run-size-test-set",
        user_id=db_user.id,
        organization_id=test_organization.id,
        status_id=db_status.id,
    )
    test_db.add(test_set)
    test_db.flush()
    for _ in range(3):
        test = Test(
            messages=[{"role": "user", "content": "Hi"}],
            user_id=db_user.id,
            organization_id=test_organization.id,
        )
        test_db.add(test)
        test_db.flush()
        test_db.execute(
            test_test_set_association.insert().values(
                test_id=test.id,
                test_set_id=test_set.id,
                organization_id=test_organization.id,
                user_id=db_user.id,
            )
        )
        # A result of the run for each, which a re-score judges again.
        test_db.add(
            TestResult(
                test_run_id=db_test_run.id,
                test_id=test.id,
                organization_id=test_organization.id,
                user_id=db_user.id,
            )
        )
    db_test_run.test_set_id = test_set.id
    db_test_run.endpoint_id = db_endpoint.id
    test_db.commit()
    return test_set, db_endpoint


class TestRunSizeQuotaGate:
    """Under the limit is not enough: a run must fit in what's left, because
    the job records one test execution per test once it ends."""

    def _install_hard_10_with_used(self, test_db, test_org_id, used):
        _install(
            QuotaPolicy(limits={QuotaResource.TEST_EXECUTIONS: 10}, overage=OveragePolicy.HARD)
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_EXECUTIONS, used)

    def test_execute_a_run_bigger_than_what_is_left_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        _bypass_model_validation,
        three_test_target,
    ):
        test_set, endpoint = three_test_target
        self._install_hard_10_with_used(test_db, test_org_id, 8)

        response = authenticated_client.post(f"/test_sets/{test_set.id}/execute/{endpoint.id}")

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        body = response.json()
        assert body["used"] == 8
        assert body["requested"] == 3
        assert body["remaining"] == 2

    def test_suggestions_beyond_what_is_left_return_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        three_test_target,
    ):
        """Explorer plays each suggestion once, so the request counts every suggestion."""
        test_set, endpoint = three_test_target
        self._install_hard_10_with_used(test_db, test_org_id, 8)

        response = authenticated_client.post(
            f"/explorer/{test_set.id}/suggestion_pipeline",
            json={"endpoint_id": str(endpoint.id), "num_suggestions": 3},
        )

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        assert response.json()["requested"] == 3

    def test_rescore_a_run_bigger_than_what_is_left_returns_402(
        self,
        authenticated_client: TestClient,
        test_db,
        test_org_id,
        clean_registry,
        three_test_target,
        db_test_run,
    ):
        """A re-score counts the run's results, one per test, as its job records each."""
        assert db_test_run.test_set_id == three_test_target[0].id
        self._install_hard_10_with_used(test_db, test_org_id, 8)

        response = authenticated_client.post(f"/test_runs/{db_test_run.id}/rescore")

        assert response.status_code == status.HTTP_402_PAYMENT_REQUIRED, response.text
        assert response.json()["requested"] == 3


class TestRequireQuotaFlowResourceWarningHeader:
    """The SOFT-policy grace band sets `QUOTA_WARNING_HEADER` on an allowed
    response, so a caller past the advertised limit is warned before the
    next request finally crosses the ceiling.

    Exercised by calling `require_quota`'s returned dependency directly
    (real `db`/`org`, no route needed) -- driving this through a real
    execute endpoint would mean standing up a full test-execution pipeline
    just to observe a response header. The HTTP wiring itself (the same
    dependency, reached via `Depends()`) is already covered end-to-end by
    `TestRequireQuotaStockResource` above.
    """

    def test_below_limit_sets_no_warning(
        self, test_db, test_org_id, authenticated_org, clean_registry
    ):
        _install(
            QuotaPolicy(
                limits={QuotaResource.TEST_EXECUTIONS: 100},
                overage=OveragePolicy.SOFT,
                overage_tolerance_percent=25,
            )
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_EXECUTIONS, 50)
        response = Response()

        dep = require_quota(QuotaResource.TEST_EXECUTIONS)
        dep(response=response, org=authenticated_org, db=test_db)

        assert QUOTA_WARNING_HEADER not in response.headers

    def test_in_the_grace_band_sets_the_warning_header(
        self, test_db, test_org_id, authenticated_org, clean_registry
    ):
        _install(
            QuotaPolicy(
                limits={QuotaResource.TEST_EXECUTIONS: 100},
                overage=OveragePolicy.SOFT,
                overage_tolerance_percent=25,
            )
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_EXECUTIONS, 110)
        response = Response()

        dep = require_quota(QuotaResource.TEST_EXECUTIONS)
        dep(response=response, org=authenticated_org, db=test_db)

        assert response.headers[QUOTA_WARNING_HEADER] == "test_executions=110/100"

    def test_at_the_ceiling_raises_instead_of_returning(
        self, test_db, test_org_id, authenticated_org, clean_registry
    ):
        from rhesis.backend.app.quota.enforcement import QuotaExceededError

        _install(
            QuotaPolicy(
                limits={QuotaResource.TEST_EXECUTIONS: 100},
                overage=OveragePolicy.SOFT,
                overage_tolerance_percent=25,
            )
        )
        increment_usage(test_db, test_org_id, QuotaResource.TEST_EXECUTIONS, 125)
        response = Response()

        dep = require_quota(QuotaResource.TEST_EXECUTIONS)
        with pytest.raises(QuotaExceededError):
            dep(response=response, org=authenticated_org, db=test_db)


class TestRequireBackstopFailsOpen:
    """``require_backstop`` guards span ingest, whose contract is that a
    billing-side problem never breaks ingestion. These call the dependency
    callable directly: the branches under test are about what the *lookup*
    returns, so driving them through a real route would mean engineering a
    broken org row rather than simply handing one over.
    """

    def _dep(self, resource=QuotaResource.TRACING_SPANS):
        return require_backstop(resource)

    @staticmethod
    def _session(monkeypatch, session):
        """The backstop checks on a short session of its own; hand it ``session``."""
        from contextlib import nullcontext

        from rhesis.backend.app.auth import quota_gates

        monkeypatch.setattr(quota_gates, "backstop_session", lambda *_args: nullcontext(session))

    def test_a_missing_org_row_allows_the_request(
        self, test_db, test_org_id, clean_registry, monkeypatch
    ):
        """The regression this guards: falling through with ``org=None``
        resolves the *community* policy, so a possibly-paid org would be
        backstopped at 10x the free tier and 402 on ingest -- caused purely
        by a lookup that failed."""
        _install(QuotaPolicy(limits={QuotaResource.TRACING_SPANS: 1}))
        increment_usage(test_db, test_org_id, QuotaResource.TRACING_SPANS, 10_000)

        class _NoOrgSession:
            def get(self, *_args, **_kwargs):
                return None

        self._session(monkeypatch, _NoOrgSession())
        # Returns None (allows) rather than raising QuotaExceededError.
        assert self._dep()(tenant_context=(test_org_id, None)) is None

    def test_no_org_in_context_allows_the_request(self, clean_registry):
        """Nothing to attribute usage to, so nothing to backstop."""
        _install(QuotaPolicy(limits={QuotaResource.TRACING_SPANS: 1}))

        assert self._dep()(tenant_context=(None, None)) is None

    def test_a_lookup_that_raises_allows_the_request(self, clean_registry, monkeypatch):
        """Fail-open covers the DB being unreachable, not just a null row."""
        _install(QuotaPolicy(limits={QuotaResource.TRACING_SPANS: 1}))

        class _BrokenSession:
            def get(self, *_args, **_kwargs):
                raise RuntimeError("connection reset")

        self._session(monkeypatch, _BrokenSession())
        assert self._dep()(tenant_context=("some-org", None)) is None
