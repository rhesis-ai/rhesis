# Backend Rules

FastAPI REST API with Celery task processing. Layered: routers → services → crud. Alongside
`app/`: `alembic/` (migrations), `jobs/` (Celery tasks), `metrics/` (evaluation).
See root `AGENTS.md` for repo-wide rules (commits, PRs, testing overview, tech stack).

## CRUD layout

`app/crud/` is one module per entity. **A new CRUD function goes in its entity's module**, and a
new entity gets a new module.

Layering is routers → services → crud, and the same "split, don't grow" rule runs down it: touching
a router means its business logic moves into a service; touching a service means its SQL moves into
`crud/`. No SQL in routers.

Explicit writes (`add`, `delete`, `merge`, Core `insert`/`update`/`delete`, raw DML) live in the
CRUD layer, and bulk updates and deletes go through `crud_utils.bulk_update`/`bulk_delete`, which
return the ids they touched; a legacy `Query.update()`/`.delete()` only returns a count.
`tests/backend/test_crud_write_boundary.py` enforces both. Its allowlist only shrinks.

**Creating many rows: stage them, don't call `create_item` in a loop.** `create_item` flushes and
re-reads each row, so N rows cost 2N round trips. `crud_utils.stage_item` runs the same checks,
assigns the id up front and leaves the flush to the caller; flush every N rows and the batch goes
in one statement, with `validate_foreign_references` already run for you.
`services/test.bulk_create_tests` stages its prompts this way. Prefer staging to
`bulk_insert_mappings`, which skips `auto_stamp` and every `after_insert` listener.

Two settings on `Base` are what make batching possible at all: `eager_defaults=False` and a
Python-side `default` for `id`. A model that declares its own `__mapper_args__` replaces Base's
rather than extending it and must repeat `eager_defaults=False`; one that redefines `id` must
repeat the default. `tests/backend/utils/test_bulk_insert_batching.py` checks every mapper.

Import the function directly — `from rhesis.backend.app.crud.explorer import
set_explorer_test_outputs`. Reaching through the parent (`from rhesis.backend.app import crud`, then
`crud.explorer.foo()`) raises `AttributeError` unless some other module happens to have imported the
submodule already, which makes it work by accident.

## Jobs layout

`jobs/` is Celery orchestration only — no business logic. Anything reusable outside a Celery
context (model resolution, response parsing, error detection) belongs in `app/services/` or
`app/utils/`; `jobs/` depends on those, never the reverse. Importing anything under
`rhesis.backend.jobs` builds the whole Celery app first (`jobs/__init__.py` eagerly imports every
task module), so a `services/` import from `jobs/` silently drags all of that in.

A "task" in this codebase is a human to-do (the `task` table, the Tasks screen). Background work is
a "job". Celery's own vocabulary — `@app.task`, `AsyncResult`, `self.request.id` — is framework API
and stays as-is; it is confined to `jobs/`.

Use `app/utils/` over `app/services/<domain>/` when more than one unrelated service needs the
helper — e.g. `app/utils/response_extractor.py` is used by explorer's invocation *and* by metric
evaluation, batch execution, and Penelope, none of which are endpoint-specific.

## Migrations

**Casts in `sa.text()`: write `CAST(:x AS type)`, never `:x::type`.** SQLAlchemy skips any `:name`
followed directly by another `:` — that's how it leaves `::` casts alone — so `ANY(:ids::uuid[])`
binds nothing, sends the literal `:ids` to the server and fails with `syntax error at or near ":"`.
Nothing warns you until the statement runs. Guarded by
`tests/backend/alembic/test_bind_param_casts.py`.

**A new table with `organization_id` or `project_id` creates its own RLS in the same migration**:
`ENABLE` and `FORCE ROW LEVEL SECURITY`, a permissive `tenant_isolation` policy, and a restrictive
`project_isolation` policy. Copy the current bodies, not older ones: `tenant_isolation` from
`f4a91c3e7b52`, `project_isolation` from `b8d2f3e4a5c6`. Nothing adds them for you: an event trigger would
need superuser, which the migration role doesn't have on CNPG. `tests/backend/security/test_rls_coverage.py`
fails when one is missing; a table that is exempt on purpose goes in its `EXEMPT_*` sets with a reason.

**Migrations must also run as an owner without BYPASSRLS** (managed Postgres: RDS, Cloud SQL,
Azure). `alembic/env.py` lifts FORCE RLS on the owner's tables while migrating and restores it before
every commit (`alembic/utils/force_rls.py`), so unscoped seed writes work there too. The
`managed-postgres-migrations` CI job runs `scripts/check_managed_postgres_migrations.py`, which
migrates with and without BYPASSRLS and fails if RLS flags, policies or seed data differ.

**A data migration over a table with `project_id` walks projects, not just orgs.** With the org bound
and `app.current_project` blank, `project_isolation` hides every project row from a non-BYPASSRLS
role. Loop over `iter_tenant_scopes(conn)` from `alembic/utils/tenant_scope.py` instead.

## Ambient Request Scope (Tenant Filtering & Stamping)

All tenant context (`organization_id`, `user_id`, `project_id`) is stored **once per request** on
`Session.info['_scope']` by `get_db_with_tenant_variables()` and automatically applied by two
SQLAlchemy event listeners — no explicit threading through router, service, or CRUD parameters is
needed.

> **Note:** The `ContextVar` (`_scope`) is **not** used for normal FastAPI/Celery request paths.
> It is only for scripts and tests that call `bind_scope()` explicitly. Do **not** call
> `current_scope()` from inside a request handler and expect it to reflect the active project —
> use `db.info.get('_scope')` instead.
>
> This is about `_scope` specifically, and the reason is that it is bound by a **sync**
> dependency, which FastAPI runs in the anyio threadpool where a `ContextVar` write cannot escape
> back to the handler's task. An `async def` dependency does not have that problem —
> `app/usage_attribution.py` relies on it. See "Usage attribution" below.

### How it works

`scope.py` defines:

- `RequestScope` — frozen dataclass holding the identity triple
- `_scope: ContextVar[RequestScope]` — for scripts/tests via `bind_scope()` only; **not** set on
  the normal request path
- `_tenant_filter_disabled: ContextVar[bool]` — separate bypass flag

`models/scope_events.py` registers two listeners:

- `auto_filter` (`Session.do_orm_execute`) — adds `WHERE organization_id=...` (and `project_id=...`)
  to every SELECT, UPDATE, DELETE automatically, including `db.execute(select(...))` and
  relationship lazy/eager loads
- `auto_stamp` (`Session.before_flush`) — fills `organization_id`, `user_id`, `project_id` on new
  ORM objects when the column is `None`

Stamping never checks a value the client supplied: validate every foreign id against the
caller's scope. `create_item`/`update_item` force the caller's `organization_id` and run
`utils/foreign_refs.validate_foreign_references` (user references, `project_id`); a write that
builds ORM objects itself, like `stage_test`, must call it too.

### Using the scope

```python
# Normal FastAPI route — nothing extra to do. Scope is bound by get_db_with_tenant_variables.

# Read past the ORM filter (e.g. project-scoped rows) WITHIN the current org:
from rhesis.backend.app.scope import bypass_tenant_filter

with bypass_tenant_filter():
    all_rows = db.query(SomeModel).all()  # filter skipped; stamp still active

# It does NOT cross organizations. The app connects as a non-BYPASSRLS role, so
# the RLS policy still applies underneath and other orgs' rows stay invisible.

# Background scripts / migrations (scope is unbound outside get_db_with_tenant_variables):
from rhesis.backend.app.scope import RequestScope, bind_scope, reset_scope

token = bind_scope(RequestScope(organization_id="...", user_id="..."))
try:
    ...
finally:
    reset_scope(token)
```

### Limitations

- `Session.bulk_insert_mappings` / `bulk_save_objects` bypass `before_flush` AND `do_orm_execute`;
  neither auto-stamp nor auto-filter apply. Include `organization_id`/`user_id`/`project_id` in
  bulk payloads manually.
- Raw SQL `INSERT`/`UPDATE`/`DELETE` bypasses both listeners. Auth uses some intentionally; tenant-
  scoped raw SQL must add explicit `WHERE` clauses or rely on RLS.
- Background scripts run outside `get_db_with_tenant_variables`. Bind scope explicitly or pass
  identity in model constructors.

### Request provenance

`provenance_of(session)` in `app/provenance.py` says who made a session's writes: actor and
credential, client channel (`X-Rhesis-Client`), IP, user agent, request id. Request sessions get it
from the request (`ProvenanceMiddleware` + `get_db()`); `BaseJob.get_db_session` binds a `system`
one for jobs. A backend call made in-process on someone's behalf (MCP, the Architect's tools) sends
`in_process_headers(...)` so the original client is not lost; it carries a per-process secret,
which is the only way to claim the `mcp` or `architect` channel. `web` and `sdk` are just what the
client says.

### Kill switch

Set `RHESIS_DISABLE_SCOPE_LISTENER=1` to disable both listeners without redeploying.

### Strict mode

The backend tests run with `RHESIS_SCOPE_STRICT_MODE=1`: an ORM statement on a tenant table with no
organization bound raises `UnboundScopeError` instead of returning no rows. Fix it by binding the
scope; `bypass_tenant_filter()` only silences the error, and RLS still hides the rows. Ignored on
staging and production.

### Test fixtures

`tests/backend/conftest.py` provides `isolate_request_scope` (autouse, resets the `ContextVar`s
per test) and `bound_scope` (opt-in, for tests that exercise the listeners directly).

### Side-channel and in-request scope binding

Three functions set tenant GUCs and/or the ORM auto-filter scope. Use the table below —
do not default to `bind_scope_to_session`.

| Situation                                                             | Function                                                |
| --------------------------------------------------------------------- | ------------------------------------------------------- |
| You own a long-lived session (Celery task, WebSocket handler, script) | `bind_scope_to_session(db, org, user, project)`         |
| Short project-scope window inside a FastAPI request                   | `with temporary_project_scope(db, org, user, project):` |
| Re-apply GUCs after a mid-request `db.commit()` (no context manager)  | `set_session_variables(db, org, user, project)`         |

**Why the distinction matters.** `bind_scope_to_session` writes `db.info['_scope']`, which activates
the ORM auto-filter for the session's remaining lifetime. Calling it inside a FastAPI request for a
temporary project window leaks the project filter into every subsequent query on that session —
queries silently return empty results or wrong counts with no error raised.

`temporary_project_scope` saves and restores both `db.info['_scope']` and the RLS GUCs for its
block. Any `db.commit()` inside the block (which triggers the `after_begin` re-apply listener) uses
the temporary project scope, not the caller's original scope. Safe to use repeatedly within a single
request session.

### GUC reset ordering invariant

`set_config(..., is_local=true)` GUCs are transaction-scoped and the pool rolls back on check-in,
so blanking them is "belt-and-suspenders". The hazard is **timing**: never blank the org/project
GUCs while ORM changes are still unflushed. A deferred write flushed under a blank
`app.current_organization` makes the strict `tenant_isolation` policy reject the `''::uuid` cast
(`invalid input syntax for type uuid: ""`). `get_db_with_tenant_variables` therefore commits
deferred writes _before_ `reset_session_context()` runs. Any new side-channel caller that resets or
blanks GUCs must commit/flush first.

## Database roles

The app connects as `APP_DB_USER`, a `NOSUPERUSER NOBYPASSRLS` role with DML-only grants:
`rhesis-user` on CNPG (stg/prd), `rhesis-app` in docker-compose, the minikube chart and the test
harness. Migrations run as `ADMIN_DB_USER`. Startup refuses a superuser or `BYPASSRLS` runtime role
unless `BACKEND_ENV=development` or `DEV_MODE=true` (the `./rh dev` stack still runs as the
superuser): `assert_runtime_role_restricted` in `app/database.py`. When the two roles differ and
the app role is missing, `migrate.sh` creates it from `alembic/create_app_role.sql`. Never give the
runtime role `BYPASSRLS` to make a query work; bind the scope instead.

## Usage attribution (LLM token accrual)

`MODEL_TOKENS` accrual is automatic. There is nothing to wire at a call site, and adding one is
not supposed to require thinking about billing.

- **Emission**: `app/utils/usage_tracking.py` registers one process-wide sink with the SDK at
  startup (FastAPI lifespan, Celery `worker_process_init`). Every model built anywhere in the
  process reports to it.
- **Who to bill**: read at emission time from `app/usage_attribution.py`'s ContextVar, bound by
  the `bind_usage_attribution` async dependency (pulled in by `get_tenant_db_session`) and by the
  Celery `task_prerun` handler.
- **Whether to skip**: `BaseLLM.usage_metered`, stamped by the model-resolution layer via
  `stamp_usage_provenance`. When `USAGE_QUOTAS_ENABLED` is true (Rhesis cloud), a `metered=False`
  model is skipped: the org supplied its own API key and pays the provider directly. When quotas
  are off (self-hosted, the default), every model accrues regardless so the usage page shows the
  full picture of what the instance spent.

Two rules for new code:

1. **Resolve models through `app/utils/user_model_utils.py`.** A bare `get_model("provider/name")`
   produces an unstamped model, which bills the org and logs `usage.unstamped_model` so the call
   site can be found and fixed.
2. **Hand work to a thread with `with_usage_attribution(fn)`** if you use `ThreadPoolExecutor` or
   `run_in_executor`. Neither copies contextvars; `asyncio.to_thread` and `anyio.to_thread` do,
   and need nothing.

Usage that arrives with no org bound is logged as `usage.unattributed` rather than dropped —
a nonzero rate there means a code path is missing its binding.

## Outbound requests to tenant URLs

Any request to a URL a tenant supplies (endpoint URLs, model `api_base`, OAuth `token_url`,
auto-configure, Jira/Confluence base URLs) goes through `app/utils/ssrf_http_client.py`:
`guarded_async_client` / `guarded_client` for HTTP, `guarded_ws_connect` for WebSockets,
`validate_outbound_url` when the request is made by a library we don't control (LiteLLM). The
guard resolves the host, refuses blocked addresses, and connects to the address it checked, on
every redirect hop. Never build a bare `httpx`/`requests`/`websockets` client for these;
`tests/backend/security/test_ssrf_egress.py` has a gate for the invoker paths.

`OUTBOUND_ALLOW_PRIVATE_NETWORKS` lets those URLs reach loopback and private networks. Unset, it is
on for `BACKEND_ENV=local`/`development` and off for `staging`/`production`; the Helm chart sets it
`false`. Jira/Confluence/GitLab base URLs, SSO issuers and webhook targets (`SafeHttpClient`)
follow it too. Link-local and cloud metadata addresses are blocked regardless. There is no egress
`NetworkPolicy` in `charts/` yet, so this guard is the only layer.

## Affordances — backend side

The backend resolves permitted actions per object and exposes them as `permitted_actions: string[]`
on response schemas that mixin `WithPermittedActions`. See `apps/frontend/AGENTS.md` for the full
three-primitives frontend contract.

Adding affordances to a new resource: add `WithPermittedActions` to the Pydantic response schema
and annotate `resource_type` on the class. The `Permission` enum in `auth/capabilities.py` must
stay in sync with the frontend `Capability` enum.

## MCP tools that return what a person wrote

`mcp_server/mcp_tools.yaml` descriptions are the only instructions most MCP clients ever see —
the Architect prompt reaches the Architect alone. So when a tool returns free text a person
wrote, attributed to them (annotations today; comments, tasks and tuning judgements when they are
exposed), its description must say three things:

- report only the rows the response contained, and never one that is not in it
- quote the text as written rather than paraphrasing it into something they did not say, and name
  the author from the field that carries them
- an empty result is the answer, not a gap to fill

This is not stylistic. Issue #2402 was an agent reporting invented reviews for a test run: because
each one is attributed to a named colleague, a fabrication reads exactly like real feedback, and
nothing in the reply marks it apart. A model handed an empty list tends to fill it, which is why
`format_list_response` states the emptiness rather than returning a bare `[]`.

`tests/backend/services/test_mcp_tools_yaml.py::TestToolsReturningWhatAPersonWrote` holds the list
of such tools. Add to it when exposing a new one.

## Feature Gating

Gated capabilities (e.g. SSO) flow through a single primitive on the backend and a mirrored one on
the frontend. No ad-hoc `if` checks scattered across routers or components.

`app/features/` holds the `FeatureRegistry`, the `FeatureName` str-Enum and the `LicenseProvider`
protocol; `app/auth/feature_gates.py` has the `require_feature` dependency (404 on denial, so
denied features don't leak by enumeration) and `has_feature` for branching.

EE code is loaded through `app/ee_bootstrap.py`, the **only** core-side import of
`rhesis.backend.ee` — a `try/except ImportError` so a Community build runs without it. That
boundary is enforced by the `community-boundary` CI job; no other file under `apps/backend/src/`
may import from `rhesis.backend.ee.*`.

Community features are never registered. `FeatureRegistry` is for EE features only; if a
capability ships in `apps/backend/` under MIT, it is unconditionally available and needs no gating.
