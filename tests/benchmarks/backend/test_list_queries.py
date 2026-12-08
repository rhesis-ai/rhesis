"""List-endpoint benchmarks on a seeded organization.

Seeds one test set with ``BENCH_SEED_TESTS`` tests (default 2000) through the
real bulk endpoint, then times the paginated list endpoints and records the
statement count each one issues. Also captures ``EXPLAIN (ANALYZE, BUFFERS)``
for the test list query the way the app issues it, so an index change is
visible as a plan change and not only as a timing.
"""

from __future__ import annotations

import os
import time

import pytest
from sqlalchemy import text

from rhesis.backend.app.database import engine
from tests.benchmarks.backend.support import (
    EngineCounter,
    app_client,
    explain,
    percentiles,
    timed_get,
)

SEED_TESTS = int(os.environ.get("BENCH_SEED_TESTS", "2000"))
# Test rows inserted for a second organization so the tenant filter has
# something to exclude. One-org databases make an organization index moot.
NOISE_TESTS = int(os.environ.get("BENCH_NOISE_TESTS", "50000"))
REPEATS = 10
LIST_URLS = [
    "/tests/?limit=25&sort_by=created_at&sort_order=desc",
    "/test_sets/?limit=25&sort_by=created_at&sort_order=desc",
    "/tests/?limit=25&skip=1000&sort_by=created_at&sort_order=desc",
]

TEST_LIST_SQL = (
    "SELECT test.id, test.turns, test.created_at FROM test "
    "WHERE test.organization_id = :org AND test.deleted_at IS NULL "
    "ORDER BY test.created_at DESC LIMIT 25 OFFSET 1000"
)


def _bulk_payload(n: int) -> dict:
    return {
        "name": f"bench seed {n}",
        "tests": [
            {
                "turns": [{"input": f"bench input {i} {os.urandom(4).hex()}"}],
                "language_code": "en",
                "requirement": f"Requirement {i % 20}",
                "topic": [f"Category {i % 10}", f"Topic {i % 15}"],
            }
            for i in range(n)
        ],
    }


def _seed_noise_org(n: int) -> str:
    """A second organization with ``n`` test rows, inserted with plain SQL."""
    from rhesis.backend.app.database import get_db
    from tests.backend.fixtures.test_setup import create_test_organization_and_user

    with get_db() as db:
        organization, user, _token = create_test_organization_and_user(
            db, org_name="bench noise org", user_email="bench-noise@rhesis.ai"
        )
        db.execute(
            text(
                "INSERT INTO test (id, turns, organization_id, user_id, created_at, updated_at) "
                "SELECT gen_random_uuid(), jsonb_build_array(jsonb_build_object('input', "
                "'noise ' || g)), :org, :user, "
                "now() - (g || ' seconds')::interval, now() FROM generate_series(1, :n) g"
            ),
            {"org": str(organization.id), "user": str(user.id), "n": n},
        )
        db.execute(text("ANALYZE test"))
        return str(organization.id)


@pytest.mark.asyncio
async def test_list_endpoints_seeded(bench_auth, results):
    org, user, token = bench_auth
    counter = EngineCounter()
    noise_org = _seed_noise_org(NOISE_TESTS) if NOISE_TESTS else None

    async with app_client(token) as client:
        start = time.perf_counter()
        response = await client.post("/test_sets/bulk", json=_bulk_payload(SEED_TESTS))
        seed_ms = (time.perf_counter() - start) * 1000
        assert response.status_code in (200, 201), response.text
        with engine.connect() as conn:
            conn.execute(text("ANALYZE test"))
            conn.commit()

        by_url = {}
        with counter.active():
            for url in LIST_URLS:
                await client.get(url)  # warm
                latencies = []
                statements = []
                for _ in range(REPEATS):
                    counter.reset()
                    ms, status = await timed_get(client, url)
                    assert status == 200, (url, status)
                    latencies.append(ms)
                    statements.append(counter.statements)
                by_url[url] = {
                    "latency_ms": percentiles(latencies),
                    "statements": max(statements),
                }

    results["scenarios"]["list_queries"] = {
        "seed_tests": SEED_TESTS,
        "noise_tests": NOISE_TESTS,
        "noise_org": noise_org,
        "seed_ms": seed_ms,
        "by_url": by_url,
        "test_list_explain": explain(TEST_LIST_SQL, {"org": org}, org_id=org, user_id=user),
    }
