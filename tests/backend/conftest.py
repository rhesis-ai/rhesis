import os
import tempfile
import time

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

# =============================================================================
# Environment Setup - MUST be done BEFORE any backend imports
# =============================================================================
# Single source of truth for test environment variables.
# The CI workflow (backend-test.yml) only sets PYTHONPATH; everything else
# is configured here so there is no duplication to keep in sync.
from tests.backend.testcontainers_setup import (
    ADMIN_PASS,
    ADMIN_USER,
    APP_PASS,
    APP_USER,
    TEMPLATE_DB,
    clone_template_database,
    ensure_template_migrated,
    ensure_test_containers,
)

_containers = ensure_test_containers()

# Each xdist worker gets its own database inside the one shared server, cloned
# from the migrated template. The name has to be settled here, at import time,
# because fixtures/database.py builds its engine from DB_NAME as it imports.
# _prepare_worker_database() below creates the database itself.
_XDIST_WORKER = os.environ.get("PYTEST_XDIST_WORKER", "main")

# Model-token accruals dispatch per call in tests, so assertions see them at once.
# test_usage_coalescer.py covers the summing path.
os.environ.setdefault("USAGE_ACCRUAL_FLUSH_SECONDS", "0")

# EE bootstrap installs SignedTokenLicenseProvider unconditionally (see
# ee/backend/.../ee/__init__.py:bootstrap()), which enforces a real signed
# license with no environment-based bypass. RBAC/SSO tests elsewhere in the
# suite exercise licensed behavior (e.g. RBAC permission enforcement), so the
# suite needs a real license, the same way a deployment enabling those
# features would. This mints one against a throwaway keypair generated for
# this test process only — it never touches the baked-in prod/nonprod keys.
# Licensing-specific tests (tests/backend/ee/licensing/) explicitly override
# RHESIS_LICENSE (and patch get_public_keys) to exercise unlicensed/expired
# paths; patch.dict restores this default afterwards.
_license_private_key = Ed25519PrivateKey.generate()
_LICENSE_TEST_PUBLIC_KEY_PEM = (
    _license_private_key.public_key()
    .public_bytes(encoding=Encoding.PEM, format=PublicFormat.SubjectPublicKeyInfo)
    .decode()
)
_LICENSE_TEST_TOKEN = jwt.encode(
    {
        "iss": "rhesis-license-issuer",
        "aud": "rhesis",
        "sub": "*",
        "iat": int(time.time()),
        "exp": int(time.time()) + 10 * 365 * 24 * 3600,
        "jti": "backend-test-suite-blanket-license",
        "lic": {
            "edition": "enterprise",
            "status": "active",
            "all_features": True,
            "features": [],
            "limits": {},
        },
    },
    _license_private_key,
    algorithm="EdDSA",
    headers={"kid": "backend-test-suite-v1"},
)

_TEST_DB_HOST = _containers["db_host"]
_TEST_DB_PORT = str(_containers["db_port"])
_TEST_DB_NAME = f"rhesis-test-{_XDIST_WORKER}"
_TEST_DB_DRIVER = "postgresql+psycopg"

_TEST_ENV_VARS = {
    "LOG_LEVEL": "WARNING",
    "RHESIS_CONNECTOR_DISABLED": "true",
    "RHESIS_PROJECT_ID": "12340000-0000-4000-8000-000000001234",
    "FRONTEND_URL": "http://localhost:3000",
    "DB_DRIVER": _TEST_DB_DRIVER,
    "DB_HOST": _TEST_DB_HOST,
    "DB_PORT": _TEST_DB_PORT,
    "DB_NAME": _TEST_DB_NAME,
    "APP_DB_USER": APP_USER,
    "APP_DB_PASS": APP_PASS,
    "ADMIN_DB_USER": ADMIN_USER,
    "ADMIN_DB_PASS": ADMIN_PASS,
    "STORAGE_SERVICE_URI": f"file://{os.path.join(tempfile.gettempdir(), 'rhesis-test-storage')}",
    "BROKER_URL": (
        f"redis://:rhesis-redis-pass@{_containers['redis_host']}:{_containers['redis_port']}/0"
    ),
    "CELERY_RESULT_BACKEND": (
        f"redis://:rhesis-redis-pass@{_containers['redis_host']}:{_containers['redis_port']}/1"
    ),
    "JWT_SECRET_KEY": "test-jwt-secret-key-for-backend-tests",
    "SESSION_SECRET_KEY": "test-session-secret-key-for-backend-tests",
    "JWT_ALGORITHM": "HS256",
    "JWT_ACCESS_TOKEN_EXPIRE_MINUTES": "10080",
    "DB_ENCRYPTION_KEY": "Zb21wZbPsUpb-c2JKj8uMugk767pWXHFTsjocd0Orac=",
    "SSO_ENCRYPTION_KEY": "9KgQ8O8Dx3xfUejfiAwkDgYMqD_2vekaNYw2WvqvJdw=",
    "OTEL_RHESIS_TELEMETRY_ENABLED": "false",
    # Skip the production-only Garak probe cache pre-warm. Each test spins up a
    # fresh TestClient (fresh app lifespan), so without this every route test
    # would launch a full-corpus Garak enumeration in a non-cancellable worker
    # thread and the concurrent pile-up would hang the suite. See the guard in
    # app/main.py's lifespan for the full rationale.
    "RHESIS_SKIP_GARAK_WARM_CACHE": "true",
    "RHESIS_LICENSE_PUBLIC_KEY": _LICENSE_TEST_PUBLIC_KEY_PEM,
    "RHESIS_LICENSE": _LICENSE_TEST_TOKEN,
    "LITELLM_LOCAL_MODEL_COST_MAP": "true",
    # Workers share one Redis and one session user, so live limits would make
    # unrelated tests 429 each other. tests/backend/security/test_rate_limiting.py
    # turns the limiter back on where it is under test.
    "RATELIMIT_ENABLED": "false",
    # Off by default in deployments. On here so the embedding tests cover the feature;
    # the tests of the off path switch it off themselves.
    "EMBEDDINGS_ENABLED": "true",
    # A query on a tenant table with no organization bound raises instead of finding nothing.
    "RHESIS_SCOPE_STRICT_MODE": "1",
    # Blank, so a developer's .env can't send real mail or turn on the email-verification
    # lock (it is SMTP-gated). Tests that need either switch it on themselves.
    "SMTP_HOST": "",
    "SMTP_USER": "",
    "SMTP_PASSWORD": "",
}


def _apply_test_env():
    """Apply (or re-apply) all test environment variables."""
    os.environ.update(_TEST_ENV_VARS)


_apply_test_env()

# =============================================================================
# Fixture imports — these trigger backend app loading which may call
# load_dotenv() and clobber our env vars.  We re-apply afterwards.
# =============================================================================

import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402


def _migrations_skipped() -> bool:
    return os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes")


def _alembic_upgrade_template() -> None:
    """Bring the template database to head. Runs once per container."""
    backend_dir = (
        Path(__file__).parent.parent.parent / "apps" / "backend" / "src" / "rhesis" / "backend"
    )

    env = os.environ.copy()
    env["DB_DRIVER"] = _TEST_DB_DRIVER
    env["DB_HOST"] = _TEST_DB_HOST
    env["DB_PORT"] = _TEST_DB_PORT
    env["DB_NAME"] = TEMPLATE_DB
    env["APP_DB_USER"] = APP_USER
    env["APP_DB_PASS"] = APP_PASS
    env["ADMIN_DB_USER"] = ADMIN_USER
    env["ADMIN_DB_PASS"] = ADMIN_PASS
    env["DB_ENCRYPTION_KEY"] = _TEST_ENV_VARS["DB_ENCRYPTION_KEY"]

    result = subprocess.run(
        ["uv", "run", "alembic", "upgrade", "heads"],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"Database migrations failed (returncode={result.returncode}):\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}\n"
            "Set RHESIS_SKIP_MIGRATIONS=1 to skip migrations for unit-only runs."
        )


def _prepare_worker_database() -> None:
    """Migrate the shared template if needed, then clone this process's database.

    Has to happen here, before the fixture imports below: importing the app
    runs ``Base.metadata.create_all`` at module scope (app/main.py), which
    connects straight away. A fixture would be far too late, and session
    fixtures have no guaranteed order between them anyway.

    Under the advisory lock in ``ensure_template_migrated`` exactly one process
    replays the 269 revisions. Everyone else waits briefly, then copies the
    result, which is a file copy rather than a second replay.
    """
    if not _migrations_skipped():
        ensure_template_migrated(_TEST_DB_HOST, _TEST_DB_PORT, _alembic_upgrade_template)

    # Cloned even when migrations are skipped. The database has to exist either
    # way, because importing the app connects at module scope; skipping the
    # clone too left RHESIS_SKIP_MIGRATIONS=1 failing at conftest import with
    # 'database "rhesis-test-main" does not exist'. With migrations skipped the
    # copy is of the empty template, which is what a unit-only run wants.
    clone_template_database(_TEST_DB_HOST, _TEST_DB_PORT, _TEST_DB_NAME)


_prepare_worker_database()

# Import all modular fixtures
from tests.backend.fixtures import *  # noqa: E402, F403

# Import all entity fixtures to make them available to tests
from tests.backend.routes.fixtures.entities import *  # noqa: E402, F403

# Re-apply test env vars — the import chain above may have called
# load_dotenv(override=True) which overwrites our settings with .env values.
_apply_test_env()


@pytest.fixture(autouse=True)
def _empty_ttl_caches():
    """Per-project lookups are cached per process (app/utils/ttl_cache.py); a value one
    test loaded must not answer the next."""
    from rhesis.backend.app.utils.ttl_cache import clear_all

    clear_all()
    yield
    clear_all()


@pytest.fixture(autouse=True)
def _enable_usage_quotas(monkeypatch):
    """Run the entire test suite with USAGE_QUOTAS_ENABLED=true.

    Without this, QuotaRegistry.get_policy short-circuits to unlimited
    limits for every org (the self-hosted default), so the existing 1,600+
    lines of quota tests all pass vacuously. The patch targets the name
    where quota/__init__.py imports the function.

    Tests that exercise the quotas-off path opt out via the
    ``quotas_disabled`` fixture (see test_quota_deployment_mode.py).
    """
    from types import SimpleNamespace

    from rhesis.backend.app.config.settings import get_application_settings

    real = get_application_settings()

    def _with_quotas_on():
        ns = SimpleNamespace(**{k: getattr(real, k) for k in real.model_fields})
        ns.usage_quotas_enabled = True
        ns.is_local = False
        return ns

    monkeypatch.setattr("rhesis.backend.app.quota.get_application_settings", _with_quotas_on)
    monkeypatch.setattr(
        "rhesis.backend.app.utils.usage_tracking.get_application_settings", _with_quotas_on
    )


@pytest.fixture
def quotas_disabled(monkeypatch):
    """Opt out of the suite-wide quotas-enabled patch for one test."""
    from rhesis.backend.app.config.settings import get_application_settings

    monkeypatch.setattr(
        "rhesis.backend.app.quota.get_application_settings", get_application_settings
    )
    monkeypatch.setattr(
        "rhesis.backend.app.utils.usage_tracking.get_application_settings",
        get_application_settings,
    )


@pytest.fixture(autouse=True)
def isolate_storage_settings_cache():
    """Ensure tests that patch storage env vars do not reuse cached settings."""
    from importlib import import_module

    get_storage_settings = import_module("rhesis.backend.app.config.settings").get_storage_settings
    get_storage_settings.cache_clear()
    yield
    get_storage_settings.cache_clear()


_ENCRYPTION_PROBE_PLAINTEXT = "db-encryption-key-guard-probe"


def _reset_encryption_caches() -> None:
    """Clear both lru_caches the DB encryption key flows through."""
    from importlib import import_module

    import_module("rhesis.backend.app.utils.encryption")._get_fernet.cache_clear()
    import_module("rhesis.backend.app.config.settings").get_security_settings.cache_clear()


@pytest.fixture(scope="session")
def _encryption_key_probe() -> str:
    """A ciphertext written once with the session's configured encryption key.

    Session-scoped so it is created before any function-scoped fixture gets the chance to
    change the key, which is what makes it a trustworthy reference point for the guard
    below.
    """
    from importlib import import_module

    return import_module("rhesis.backend.app.utils.encryption").encrypt(_ENCRYPTION_PROBE_PLAINTEXT)


@pytest.fixture(autouse=True)
def clear_permission_cache():
    """Drop cached permission decisions between tests.

    The cache is process-global (an in-memory dict here; Redis in production),
    so it outlives the per-test Postgres rollback and leaks across every file a
    worker runs. Decisions are keyed by (user, org, capability) and
    computed from rows that RLS can hide: an authenticated request made while
    the shared session is scoped to some other org resolves every capability
    as denied and caches that. Later tests then get 403s from a request that
    has nothing wrong with it, in a different file, which is near-impossible
    to trace back.
    """
    from rhesis.backend.app.services.permission_cache import get_permission_cache

    get_permission_cache().clear_all()
    yield


@pytest.fixture(autouse=True)
def guard_db_encryption_key(_encryption_key_probe):
    """Fail the test that leaves the DB encryption key unusable, and repair it.

    The key reaches Fernet through two lru_caches (``get_security_settings()``, then
    ``_get_fernet()``), so restoring ``DB_ENCRYPTION_KEY`` is not sufficient on its own. A
    test that sets a throwaway key while those caches happen to be empty bakes it into the
    cached Fernet, and putting the env var back afterwards does not rebuild it. Everything
    encrypted earlier in the session then fails to decrypt, which is how two fixtures under
    ``tests/backend/utils/`` once turned ~50 unrelated route tests red with DecryptionError
    while reading the session auth token, for the remainder of the run.

    Comparing the env var would not have caught that, because it *was* restored correctly.
    So this decrypts a probe written with the original key: the same operation the real
    failure performed, against the same cached Fernet.

    Repairs before failing, so the guilty test is the only casualty instead of the first of
    many. To swap the key inside a test deliberately, follow
    ``tests/backend/test_encryption.py`` and clear both caches after restoring it.
    """
    yield

    from importlib import import_module

    encryption = import_module("rhesis.backend.app.utils.encryption")

    expected_key = _TEST_ENV_VARS["DB_ENCRYPTION_KEY"]
    actual_key = os.environ.get("DB_ENCRYPTION_KEY")

    try:
        probe_ok = encryption.decrypt(_encryption_key_probe) == _ENCRYPTION_PROBE_PLAINTEXT
    except Exception:
        # Any failure to read back our own probe means the effective key changed.
        probe_ok = False

    if actual_key == expected_key and probe_ok:
        return

    # Repair first: leave the session usable whatever we report.
    os.environ["DB_ENCRYPTION_KEY"] = expected_key
    _reset_encryption_caches()

    cause = (
        "the cached Fernet no longer matches it"
        if actual_key == expected_key
        else f"DB_ENCRYPTION_KEY is now {actual_key!r}"
    )
    pytest.fail(
        f"This test left the DB encryption key unusable: {cause}. Anything encrypted "
        "earlier in the session, the auth token included, would fail to decrypt for every "
        "test after this one. The key has been restored so the rest of the run is "
        "unaffected. If this test changes the key on purpose, clear both caches after "
        "restoring it (see _reset_encryption_caches in tests/backend/test_encryption.py).",
        pytrace=False,
    )


@pytest.fixture(autouse=True)
def _ensure_ee_features_registered():
    """Re-bootstrap EE features when the registry has been wiped.

    :class:`~rhesis.backend.app.features.FeatureRegistry` and
    :mod:`~rhesis.backend.app.auth.provider_hooks` are both process-global
    state, populated once by ``ee.bootstrap()`` at app import time — it never
    runs again during a test session. A unit test elsewhere that calls
    ``FeatureRegistry.reset()`` (for isolation) leaves the registry empty for
    the rest of the suite: every later test then sees RBAC as unregistered,
    ``PermissionAuthorizationProvider._rbac_available()`` returns False, and
    every RBAC permission check silently falls back to the community
    provider, denying broadly (explorer, requirement, endpoint, etc.).

    Cheap: dict inserts plus ``app.include_router`` on a mock. The enricher
    list is reset first so re-running ``bootstrap`` does not leave stale
    callbacks behind from a previous run. Autouse + suite-wide (not just
    ``tests/backend/ee/``) since the wipe can be triggered by tests anywhere
    (e.g. ``tests/backend/app/test_feature_registry.py``,
    ``tests/backend/routes/test_features.py``) and affects tests anywhere.
    """
    from rhesis.backend.app.features import FeatureRegistry

    if not FeatureRegistry._features:
        from unittest.mock import MagicMock

        from rhesis.backend.app.auth.provider_hooks import reset_enrichers
        from rhesis.backend.ee import bootstrap

        reset_enrichers()
        bootstrap(MagicMock())

    # Restore the EE authorization provider too. test_rbac.py and
    # test_permission_cache.py call _AuthorizationRegistry.reset() in teardown,
    # which swaps the active provider back to the permissive community
    # DefaultAuthorizationProvider. That reset does NOT clear _features, so the
    # branch above won't catch it — reinstall the EE provider directly so RBAC
    # is actually enforced for the next test. This runs before a test's own
    # setup_method, so provider-swapping tests that reset in their own setup
    # still take precedence for their duration.
    try:
        from rhesis.backend.app.auth.rbac import (
            get_authorization_provider,
            set_authorization_provider,
        )
        from rhesis.backend.ee.rbac.provider import PermissionAuthorizationProvider
    except ImportError:
        pass  # community build — no EE provider to restore
    else:
        if not isinstance(get_authorization_provider(), PermissionAuthorizationProvider):
            set_authorization_provider(PermissionAuthorizationProvider())

    # Restore the capability catalog if empty. auth/test_rbac.py and
    # test_object_level_auth.py call reset_capabilities() in teardown, leaving
    # _capability_cache = None; get_all_capabilities() then returns []. A
    # built-in role's permission set is computed as set(catalog), so an empty
    # catalog gives even Owner *zero* permissions — 403 on everything. Existing
    # re-register guards live only in security/, ee/rbac/, and
    # test_capabilities.py; restore it suite-wide here so routes/ tests (which
    # authorize against the shared Owner user) aren't denied wholesale.
    from rhesis.backend.app.auth.capabilities import get_all_capabilities, register_capabilities

    if not get_all_capabilities():
        from rhesis.backend.app.main import app

        register_capabilities(app)
    yield


# Fixtures whose transitive graph can result in a real, authorized DB query
# (an HTTP request through a TestClient, or a raw session with RLS context
# set). request.fixturenames is pytest's fully-resolved transitive set, so a
# test that only depends on e.g. test_entity_type (which itself depends on
# test_db) still matches here even though it never names test_db directly.
_DB_TOUCHING_FIXTURES = frozenset(
    {
        "client",
        "authenticated_client",
        "owner_client",
        "test_db",
        "real_commit_test_db",
        "real_commit_client",
    }
)


@pytest.fixture(autouse=True)
def _ensure_session_user_is_owner(request, _ensure_ee_features_registered):
    """Guarantee the shared session-auth user holds the built-in Owner role.

    With RBAC enforced (see _ensure_ee_features_registered), every
    authenticated request from the shared test user is authorized against its
    ``organization_member`` role. The role must reliably be **Owner** — the
    creation flow seeds it as Member and the one-time promotion is fragile
    across the heavy load_initial_data path — so re-assert it here, per test,
    on a dedicated committed connection that the auth middleware's fresh
    get_db() will see. Idempotent and cheap (two indexed lookups when already
    correct). No-op in community builds or before session auth is created.

    Skipped entirely for tests whose fixture graph touches none of
    _DB_TOUCHING_FIXTURES: with no client and no DB session, a test has no way
    to make an authorized request or query tenant-scoped data, so the Owner
    guarantee is moot. This is what actually removes the per-test DB
    round-trip for the ~2,000 pure-unit tests in the suite (confirmed via a
    static scan there is no test that reaches an authorized DB path without
    one of these fixtures in its transitive graph).

    Depends on _ensure_ee_features_registered so RBAC is registered first.
    """
    if not _DB_TOUCHING_FIXTURES.intersection(request.fixturenames):
        yield
        return

    from tests.backend.fixtures import auth as _auth

    cache = _auth._session_auth_cache
    if cache is not None:
        import uuid as _uuid

        from tests.backend.fixtures.database import AdminSessionLocal
        from tests.backend.fixtures.test_setup import ensure_owner_membership

        org_id, user_id, _token = cache
        db = AdminSessionLocal()
        try:
            ensure_owner_membership(db, _uuid.UUID(org_id), _uuid.UUID(user_id))
            db.commit()
        except Exception as exc:  # never fail a test on the safety net itself
            db.rollback()
            print(f"⚠️ could not ensure session user Owner role: {exc}")
        finally:
            db.close()
    yield


# =============================================================================
# Session-scoped database migrations
# =============================================================================


@pytest.fixture(scope="session", autouse=True)
def run_migrations_once():
    """Kept as the schema-readiness anchor other fixtures depend on.

    The work itself happens in ``_prepare_worker_database`` at import time;
    see its docstring for why it cannot live in a fixture.
    """
    yield


# Simple fixtures for testing markers functionality


@pytest.fixture
def sample_prompt():
    return "Generate tests for a financial chatbot that helps with loans"


@pytest.fixture
def mock_test_data():
    return {
        "test_cases": [
            {"input": "What's my balance?", "expected": "account_inquiry"},
            {"input": "How do I apply for a loan?", "expected": "loan_application"},
        ]
    }


# All modular fixtures are now imported from tests.backend.fixtures


# ============================================================================
# Telemetry Testing Fixtures
# ============================================================================


@pytest.fixture
def disable_telemetry():
    """Fixture to disable telemetry for a test."""
    from rhesis.backend.telemetry.instrumentation import (
        _TELEMETRY_GLOBALLY_ENABLED,
        _set_telemetry_enabled_for_testing,
    )

    original_state = _TELEMETRY_GLOBALLY_ENABLED
    _set_telemetry_enabled_for_testing(False)
    yield
    _set_telemetry_enabled_for_testing(original_state)


@pytest.fixture
def enable_telemetry():
    """Fixture to enable telemetry for a test."""
    from rhesis.backend.telemetry.instrumentation import (
        _TELEMETRY_GLOBALLY_ENABLED,
        _set_telemetry_enabled_for_testing,
    )

    original_state = _TELEMETRY_GLOBALLY_ENABLED
    _set_telemetry_enabled_for_testing(True)
    yield
    _set_telemetry_enabled_for_testing(original_state)


@pytest.fixture
def telemetry_context():
    """Fixture to provide telemetry context management for testing."""
    from rhesis.backend.telemetry.instrumentation import (
        _TELEMETRY_GLOBALLY_ENABLED,
        _set_telemetry_enabled_for_testing,
    )

    class TelemetryContext:
        def __init__(self):
            self.original_state = _TELEMETRY_GLOBALLY_ENABLED

        def enable(self):
            _set_telemetry_enabled_for_testing(True)

        def disable(self):
            _set_telemetry_enabled_for_testing(False)

        def restore(self):
            _set_telemetry_enabled_for_testing(self.original_state)

    context = TelemetryContext()
    yield context
    context.restore()


@pytest.fixture(autouse=True)
def isolate_telemetry_context():
    """
    Auto-use fixture that ensures telemetry context variables are isolated per test.
    This prevents context leakage between tests.
    """
    from rhesis.backend.telemetry.instrumentation import (
        _telemetry_enabled,
        _telemetry_org_id,
        _telemetry_user_id,
    )

    _telemetry_enabled.set(False)
    _telemetry_user_id.set(None)
    _telemetry_org_id.set(None)

    yield

    _telemetry_enabled.set(False)
    _telemetry_user_id.set(None)
    _telemetry_org_id.set(None)


@pytest.fixture(autouse=True)
def isolate_request_scope():
    """
    Per-test isolation of the RequestScope and tenant-filter-bypass ContextVars.

    Ensures no scope leaks between tests. Mirrors isolate_telemetry_context above.

    IMPORTANT: This fixture resets scope to the *unbound* default (all None).
    The auto-filter listener is a no-op when scope is unbound, so existing tests
    that pass explicit organization_id parameters to CRUD functions are unaffected.
    Do NOT bind scope from test_db; use the bound_scope helper fixture instead.
    """
    from rhesis.backend.app.scope import RequestScope, _scope, _tenant_filter_disabled

    scope_token = _scope.set(RequestScope())  # all-None default
    bypass_token = _tenant_filter_disabled.set(False)
    try:
        yield
    finally:
        _scope.reset(scope_token)
        _tenant_filter_disabled.reset(bypass_token)


@pytest.fixture
def bound_scope():
    """
    Helper fixture for tests that want to exercise the auto-filter/auto-stamp listeners.

    Usage:
        def test_something(test_db, bound_scope):
            with bound_scope(organization_id="...", user_id="..."):
                results = test_db.query(SomeModel).all()  # scope-filtered
    """
    from contextlib import contextmanager

    from rhesis.backend.app.scope import RequestScope, _scope

    @contextmanager
    def _bind(organization_id=None, user_id=None, project_id=None):
        token = _scope.set(
            RequestScope(organization_id=organization_id, user_id=user_id, project_id=project_id)
        )
        try:
            yield
        finally:
            _scope.reset(token)

    return _bind


@pytest.fixture(autouse=True)
def forbid_implicit_lazy_loads():
    """Raise instead of silently lazy-loading any relationship not eager-loaded via include().

    Catches the N+1 pattern fixed in #2244, where a relationship missing from
    QueryBuilder.with_related()/include() lazy-loads transparently on first
    access. Injects raiseload('*', sql_only=True) into every ORM SELECT via
    SessionEvents.do_orm_execute; already eager-loaded relationships are
    unaffected. do_orm_execute covers session.query(...), session.execute(select(...)),
    and session.get(...) alike, unlike Query.before_compile which only fires for
    the legacy session.query() API.

    Autouse set as true: every test uses this.
    """
    from sqlalchemy import event
    from sqlalchemy.orm import Session, raiseload

    def _raise_on_unloaded(orm_execute_state):
        if orm_execute_state.is_select:
            orm_execute_state.statement = orm_execute_state.statement.options(
                raiseload("*", sql_only=True)
            )

    event.listen(Session, "do_orm_execute", _raise_on_unloaded)
    try:
        yield
    finally:
        event.remove(Session, "do_orm_execute", _raise_on_unloaded)


@pytest.fixture(autouse=True)
def disable_enrichment(request, monkeypatch):
    """
    Never queue trace evaluations from tests by default.

    Storing spans enriches them inline (pure computation); evaluation is a Celery task
    that would need a broker. Tested separately in test_enrichment*.py, which are
    excluded from this mock.
    """
    test_module = request.node.fspath.basename
    if "test_enrichment" in test_module:
        yield
        return

    def mock_enqueue_evaluation(self, trace_id, project_id, organization_id, root_span_id=None):
        return False

    monkeypatch.setattr(
        "rhesis.backend.app.services.telemetry.enrichment.EnrichmentService.enqueue_evaluation",
        mock_enqueue_evaluation,
    )

    yield
