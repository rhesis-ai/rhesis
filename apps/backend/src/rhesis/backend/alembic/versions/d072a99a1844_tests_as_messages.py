"""Write tests as messages

A test was ``turns``: each a user input with an optional written ``reply`` (history) and its
own ``expect``. It is now ``messages`` of ``{role, content, files}``, with each reply's
expectations in ``expect.replies`` by place. Goal, restrictions and the contract belong to a
simulation, so a test without one loses its goal and restrictions (tuning cases, the tests
with a ``metric_id``, keep their goal: the tuning judge reads it). Targets are named after
messages: ``turn`` becomes ``reply`` and ``conversation`` becomes ``test``.

Schema: ``test.turns`` becomes ``test.messages`` (check ``ck_test_messages_array``),
``min_turns`` / ``max_turns`` become ``min_messages`` / ``max_messages``, a ``contract``
column takes the contract out of ``expect``, and the stats views' ``simulate`` and
``sent_turns`` become ``has_simulation`` and ``sent_messages``.

Data, each tenant scope bound in turn and walked in keyset pages that commit one at a time,
as in ``21092829fe9f``:

- ``test``: messages, expect, contract, goal and restrictions, and its own metrics' targets;
- ``test_result``: ``test_spec`` and ``test_output`` (messages, ``error.place``,
  ``stop_reason`` ``max_turns`` to ``max_messages``);
- targets in ``metric.config``, ``saved_target.target``, ``test_run.run_config`` and
  ``test_run_schedule.run_config`` metrics, and ``architect_session.plan_data`` metrics;
- ``metric_result``: the ``target`` column, and the ``turn`` key of unit rows' details;
- ``annotation``: ``turn`` targets become ``reply`` ("Turn 2" becomes "Reply 2").

The conversions are frozen copies on plain dicts of ``rhesis.sdk.spec.legacy``. A converted
row is left alone, so a rerun only does what's left. The downgrade renames the columns back,
writes tests, targets, annotations and unit rows in the old shape, and leaves result specs
and outputs as they are.

Revision ID: d072a99a1844
Revises: a6dd68a61b3d
Create Date: 2026-12-21
"""

import json
import logging
import re
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Sequence, Tuple, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "d072a99a1844"
down_revision: Union[str, None] = "a6dd68a61b3d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

_PAGE_SIZE = 500
_LOCK_TIMEOUT = "120s"
_ZERO_ID = "00000000-0000-0000-0000-000000000000"

# --- Frozen conversions ---------------------------------------------------------------------

_MOVED_TO_SIMULATION = ("goal", "restrictions", "contract")
_RENAMED_LIMITS = {"min_turns": "min_messages", "max_turns": "max_messages"}
RENAMED_KINDS = {"turn": "reply", "conversation": "test"}
_RENAMED_READERS = {"conversation.input": "reply.input", "conversation.output": "reply.output"}
_OLD_KINDS = {new: old for old, new in RENAMED_KINDS.items()}
_OLD_READERS = {new: old for old, new in _RENAMED_READERS.items()}


def upgrade_target(target: Any, kinds=RENAMED_KINDS, readers=_RENAMED_READERS) -> Any:
    """A saved target (a kind, or an object) with its kind and readers renamed."""
    if isinstance(target, str):
        return kinds.get(target, target)
    if not isinstance(target, dict):
        return target
    target = dict(target)
    if target.get("on") in kinds:
        target["on"] = kinds[target["on"]]
    read = target.get("read")
    if isinstance(read, dict):
        target["read"] = {
            k: readers.get(v, v) if isinstance(v, str) else v for k, v in read.items()
        }
    return target


def downgrade_target(target: Any) -> Any:
    return upgrade_target(target, _OLD_KINDS, _OLD_READERS)


def upgrade_metrics(metrics: Any, convert: Callable[[Any], Any] = upgrade_target) -> Any:
    """A list of metric configs (or run metrics) with each ``target`` converted."""
    if not isinstance(metrics, list):
        return metrics
    return [
        {**m, "target": convert(m["target"])} if isinstance(m, dict) and m.get("target") else m
        for m in metrics
    ]


def _reply_expect(expect: Any) -> Dict[str, Any]:
    expect = expect if isinstance(expect, dict) else {}
    return {k: expect[k] for k in ("response", "tool_calls") if expect.get(k) is not None}


def is_old_turns(turns: Any) -> bool:
    """Whether a stored list is turns rather than messages: no item has a role."""
    return isinstance(turns, list) and any(
        isinstance(item, dict) and "role" not in item for item in turns
    )


def messages_of(turns: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Turns as messages, and what each reply expects by place (trailing empties dropped)."""
    messages: List[Dict[str, Any]] = []
    replies: List[Dict[str, Any]] = []
    for turn in turns if isinstance(turns, list) else []:
        if not isinstance(turn, dict):
            continue
        user: Dict[str, Any] = {"role": "user", "content": turn.get("input") or ""}
        if turn.get("files"):
            user["files"] = turn["files"]
        messages.append(user)
        if turn.get("reply") is not None:
            messages.append({"role": "assistant", "content": turn["reply"]})
            replies.append({})
        else:
            replies.append(_reply_expect(turn.get("expect")))
    while replies and not replies[-1]:
        replies.pop()
    return messages, replies


def turns_of(messages: Any, replies: Any) -> List[Dict[str, Any]]:
    """Messages back as turns: a user message and the assistant message after it."""
    turns: List[Dict[str, Any]] = []
    replies = replies if isinstance(replies, list) else []
    for message in messages if isinstance(messages, list) else []:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "assistant" and turns:
            turns[-1]["reply"] = message.get("content") or ""
            turns[-1].pop("expect", None)
            continue
        turn: Dict[str, Any] = {"input": message.get("content") or ""}
        if message.get("files"):
            turn["files"] = message["files"]
        place = len(turns)
        expect = replies[place] if place < len(replies) else None
        if isinstance(expect, dict) and expect:
            turn["expect"] = expect
        turns.append(turn)
    return turns


def upgrade_spec(spec: Any) -> Any:
    """Frozen copy of ``rhesis.sdk.spec.legacy.upgrade_spec``, also renaming the targets of
    a spec already written as messages."""
    if not isinstance(spec, dict):
        return spec
    spec = dict(spec)
    if spec.get("metrics"):
        spec["metrics"] = upgrade_metrics(spec["metrics"])
    if "turns" not in spec and "messages" in spec:
        return spec
    expect = dict(spec.get("expect") or {})
    messages, replies = messages_of(spec.pop("turns", None) or [])
    simulation = spec.get("simulation")
    if isinstance(simulation, dict):
        simulation = {_RENAMED_LIMITS.get(k, k): v for k, v in simulation.items()}
        for field in _MOVED_TO_SIMULATION:
            if expect.get(field) is not None and simulation.get(field) is None:
                simulation[field] = expect[field]
        spec["simulation"] = simulation
    new_expect: Dict[str, Any] = {}
    if expect.get("tool_calls") is not None:
        new_expect["tool_calls"] = expect["tool_calls"]
    if replies:
        new_expect["replies"] = replies
    spec["messages"] = messages
    spec["expect"] = new_expect
    return spec


_USER_KEYS = ("files", "span_id", "reasoning")
_REPLY_KEYS = ("span_id", "context", "metadata", "tool_calls", "fields", "error")


def upgrade_output(output: Any) -> Any:
    """Frozen copy of ``rhesis.sdk.spec.legacy.upgrade_output``."""
    if not isinstance(output, dict):
        return output
    output = dict(output)
    if "turns" in output:
        messages: List[Dict[str, Any]] = []
        for turn in output.pop("turns") or []:
            if not isinstance(turn, dict):
                continue
            place, source = turn.get("index", len(messages) // 2), turn.get("source", "script")
            user = {"role": "user", "place": place, "source": source, "content": turn.get("input")}
            user.update({k: turn[k] for k in _USER_KEYS if turn.get(k) is not None})
            reply = {"role": "assistant", "place": place, "source": source}
            reply.update({k: turn[k] for k in _REPLY_KEYS if turn.get(k) is not None})
            if turn.get("reply") is not None:
                reply["content"] = turn["reply"]
            messages += [user, reply]
        output["messages"] = messages
    error = output.get("error")
    if isinstance(error, dict) and "turn_index" in error:
        error = dict(error)
        place = error.pop("turn_index")
        if place is not None:
            error["place"] = place
        output["error"] = error
    if output.get("stop_reason") == "max_turns":
        output["stop_reason"] = "max_messages"
    return output


def upgrade_test(row: Dict[str, Any]) -> Dict[str, Any]:
    """A test row's shape columns in the new shape. ``row`` holds ``messages`` (old turns
    until converted), ``simulate``, ``goal``, ``restrictions``, ``expect``, ``contract``,
    ``metrics`` and ``metric_id``."""
    expect = dict(row.get("expect") or {})
    new = {
        "messages": row.get("messages") or [],
        "expect": expect,
        "contract": row.get("contract"),
        "goal": row.get("goal"),
        "restrictions": row.get("restrictions"),
        "metrics": upgrade_metrics(row.get("metrics") or []),
    }
    if is_old_turns(new["messages"]):
        messages, replies = messages_of(new["messages"])
        new["messages"] = messages
        if replies:
            expect["replies"] = replies
    contract = expect.pop("contract", None)
    if row.get("simulate"):
        new["contract"] = new["contract"] if new["contract"] is not None else contract
    else:
        new["contract"] = None
        if row.get("metric_id") is None:
            new["goal"] = new["restrictions"] = None
    for field in list(expect):
        if field not in ("tool_calls", "replies"):
            expect.pop(field)
    return new


def downgrade_test(row: Dict[str, Any]) -> Dict[str, Any]:
    """A test row's shape columns back in the old shape."""
    expect = dict(row.get("expect") or {})
    replies = expect.pop("replies", None)
    if row.get("contract") is not None:
        expect["contract"] = row["contract"]
    messages = row.get("messages") or []
    turns = messages if is_old_turns(messages) else turns_of(messages, replies)
    return {
        "messages": turns,
        "expect": expect,
        "contract": None,
        "goal": row.get("goal"),
        "restrictions": row.get("restrictions"),
        "metrics": upgrade_metrics(row.get("metrics") or [], downgrade_target),
    }


def upgrade_plan(plan: Any, convert: Callable[[Any], Any] = upgrade_target) -> Any:
    if not isinstance(plan, dict) or not isinstance(plan.get("metrics"), list):
        return plan
    return {**plan, "metrics": upgrade_metrics(plan["metrics"], convert)}


def upgrade_run_config(config: Any, convert: Callable[[Any], Any] = upgrade_target) -> Any:
    return upgrade_plan(config, convert)


def upgrade_metric_config(config: Any, convert: Callable[[Any], Any] = upgrade_target) -> Any:
    if not isinstance(config, dict) or config.get("target") is None:
        return config
    return {**config, "target": convert(config["target"])}


# --- Schema ---------------------------------------------------------------------------------

_SENT = """(
        SELECT (count(*) FILTER (WHERE m ->> 'role' = 'user')
            - count(*) FILTER (WHERE m ->> 'role' = 'assistant'))::integer
        FROM jsonb_array_elements({messages}) AS m
    )"""
_LIVE = f""",
    t.simulate AS has_simulation,
    CASE WHEN t.id IS NOT NULL THEN {_SENT.format(messages="t.messages")} END AS sent_messages"""
_RAN = f""",
    CASE WHEN trs.test_spec IS NOT NULL
        THEN COALESCE(jsonb_typeof(trs.test_spec -> 'simulation') = 'object', false)
        ELSE t.simulate END AS has_simulation,
    CASE WHEN trs.test_spec IS NOT NULL
            THEN {_SENT.format(messages="COALESCE(trs.test_spec -> 'messages', '[]'::jsonb)")}
        WHEN t.id IS NOT NULL THEN {_SENT.format(messages="t.messages")} END AS sent_messages"""
# The old columns, as b37df114a85a wrote them.
_OLD_SENT = """(
        SELECT count(*)::integer FROM jsonb_array_elements({turns}) AS turn
        WHERE turn ->> 'reply' IS NULL
    )"""
_OLD_LIVE = f""",
    t.simulate,
    CASE WHEN t.id IS NOT NULL THEN {_OLD_SENT.format(turns="t.turns")} END AS sent_turns"""
_OLD_RAN = f""",
    CASE WHEN trs.test_spec IS NOT NULL
        THEN COALESCE(jsonb_typeof(trs.test_spec -> 'simulation') = 'object', false)
        ELSE t.simulate END AS simulate,
    CASE WHEN trs.test_spec IS NOT NULL
            THEN {_OLD_SENT.format(turns="COALESCE(trs.test_spec -> 'turns', '[]'::jsonb)")}
        WHEN t.id IS NOT NULL THEN {_OLD_SENT.format(turns="t.turns")} END AS sent_turns"""
_VIEWS = {
    "v_test_result_stats": (_RAN, _OLD_RAN),
    "v_metric_stats": (_RAN, _OLD_RAN),
    "v_test_stats": (_LIVE, _OLD_LIVE),
}
_OLD_COLUMNS = (
    r",\s*(?:t\.simulate|CASE\s+WHEN\s+trs\.test_spec\b.*?END AS simulate),.*?AS sent_turns"
)
_NEW_COLUMNS = (
    r",\s*(?:t\.simulate AS has_simulation|CASE\s+WHEN\s+trs\.test_spec\b.*?END AS has_simulation)"
    r",.*?AS sent_messages"
)


def _rewrite_view(conn, view: str, pattern: str, replacement: str) -> None:
    """Recreate the view from its live definition with its shape columns swapped, keeping its
    grants. A view already in the wanted shape is left alone."""
    definition = conn.execute(sa.text(f"SELECT pg_get_viewdef('{view}'::regclass, true)")).scalar()
    definition, changed = re.subn(pattern, lambda _m: replacement, definition, count=1, flags=re.S)
    if changed != 1:
        logger.info("%s: shape columns already rewritten", view)
        return
    grantees = conn.execute(
        sa.text(
            "SELECT DISTINCT grantee FROM information_schema.role_table_grants"
            " WHERE table_schema = 'public' AND table_name = :view"
            " AND privilege_type = 'SELECT' AND grantee <> CURRENT_USER"
        ),
        {"view": view},
    ).scalars()
    targets = ["PUBLIC" if g == "PUBLIC" else f'"{g}"' for g in grantees]
    conn.execute(sa.text(f"DROP VIEW {view}"))
    conn.execute(sa.text(f"CREATE VIEW {view} WITH (security_invoker = true) AS {definition}"))
    for target in targets:
        conn.execute(sa.text(f"GRANT SELECT ON {view} TO {target}"))


def _columns(conn) -> set:
    return {c["name"] for c in sa.inspect(conn).get_columns("test")}


_RENAMES = (("turns", "messages"), ("min_turns", "min_messages"), ("max_turns", "max_messages"))


def schema_upgrade(conn) -> None:
    columns = _columns(conn)
    for old, new in _RENAMES:
        if old in columns and new not in columns:
            conn.execute(sa.text(f"ALTER TABLE test RENAME COLUMN {old} TO {new}"))
    if _has_constraint(conn, "ck_test_turns_array"):
        conn.execute(
            sa.text(
                "ALTER TABLE test RENAME CONSTRAINT ck_test_turns_array TO ck_test_messages_array"
            )
        )
    conn.execute(sa.text("ALTER TABLE test ADD COLUMN IF NOT EXISTS contract JSONB"))
    for view, (new, _old) in _VIEWS.items():
        _rewrite_view(conn, view, _OLD_COLUMNS, new)


def schema_downgrade(conn) -> None:
    for view, (_new, old) in _VIEWS.items():
        _rewrite_view(conn, view, _NEW_COLUMNS, old.replace("t.turns", "t.messages"))
    conn.execute(sa.text("ALTER TABLE test DROP COLUMN IF EXISTS contract"))
    if _has_constraint(conn, "ck_test_messages_array"):
        conn.execute(
            sa.text(
                "ALTER TABLE test RENAME CONSTRAINT ck_test_messages_array TO ck_test_turns_array"
            )
        )
    columns = _columns(conn)
    for old, new in _RENAMES:
        if new in columns and old not in columns:
            conn.execute(sa.text(f"ALTER TABLE test RENAME COLUMN {new} TO {old}"))


def _has_constraint(conn, name: str) -> bool:
    return bool(
        conn.execute(
            sa.text("SELECT 1 FROM pg_constraint WHERE conname = :name"), {"name": name}
        ).scalar()
    )


# --- Walking the tables ---------------------------------------------------------------------

_SCOPE = """organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
      AND id > CAST(:after AS uuid)"""

_TEST_COLUMNS = ("messages", "expect", "contract", "goal", "restrictions", "metrics")
_JSON_TEST_COLUMNS = ("messages", "expect", "contract", "metrics")

_TEST_PAGE = sa.text(f"""
    SELECT CAST(id AS text) AS id, messages, simulate, goal, restrictions, expect, contract,
           metrics, metric_id
    FROM test WHERE {_SCOPE}
    ORDER BY id LIMIT :limit
""")

_TEST_WRITE = sa.text("""
    UPDATE test SET messages = CAST(:messages AS jsonb), expect = CAST(:expect AS jsonb),
        contract = CAST(:contract AS jsonb), goal = :goal, restrictions = :restrictions,
        metrics = CAST(:metrics AS jsonb)
    WHERE id = CAST(:id AS uuid)
""")


def _test_rows(conn, scope: Dict[str, Any], convert) -> int:
    changed = 0
    after = _ZERO_ID
    while True:
        rows = conn.execute(_TEST_PAGE, {**scope, "after": after}).mappings().all()
        if not rows:
            return changed
        writes = []
        for row in rows:
            new = convert(dict(row))
            if any(new[c] != row[c] for c in _TEST_COLUMNS):
                write = {
                    c: None if new[c] is None else json.dumps(new[c]) for c in _JSON_TEST_COLUMNS
                }
                write.update(id=row["id"], goal=new["goal"], restrictions=new["restrictions"])
                writes.append(write)
        if writes:
            conn.execute(_TEST_WRITE, writes)
        changed += len(writes)
        after = rows[-1]["id"]


def _json_rows(conn, scope, table: str, columns: Dict[str, Callable[[Any], Any]]) -> int:
    """Convert JSONB ``columns`` of ``table`` in one scope; returns the rows changed."""
    names = list(columns)
    select = ", ".join(names)
    page = sa.text(f"""
        SELECT CAST(id AS text) AS id, {select} FROM {table}
        WHERE {_SCOPE} AND ({" OR ".join(f"{n} IS NOT NULL" for n in names)})
        ORDER BY id LIMIT :limit
    """)
    sets = ", ".join(f"{n} = CAST(:{n} AS jsonb)" for n in names)
    write = sa.text(f"UPDATE {table} SET {sets} WHERE id = CAST(:id AS uuid)")
    changed = 0
    after = _ZERO_ID
    while True:
        rows = conn.execute(page, {**scope, "after": after}).mappings().all()
        if not rows:
            return changed
        writes = []
        for row in rows:
            new = {n: convert(row[n]) for n, convert in columns.items()}
            if any(new[n] != row[n] for n in names):
                params = {n: None if new[n] is None else json.dumps(new[n]) for n in names}
                writes.append({**params, "id": row["id"]})
        if writes:
            conn.execute(write, writes)
        changed += len(writes)
        after = rows[-1]["id"]


def _sql_batches(conn, scope, statement: str) -> int:
    """Run an UPDATE of at most ``:limit`` rows until it changes none."""
    changed = 0
    while True:
        count = conn.execute(sa.text(statement), scope).rowcount
        changed += count
        if not count:
            return changed


_RESULT_SCOPE = """organization_id = CAST(:org_id AS uuid)
          AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)"""


def _metric_result_sql(old_kinds: Dict[str, str], old_key: str, new_key: str) -> str:
    cases = " ".join(f"WHEN '{old}' THEN '{new}'" for old, new in old_kinds.items())
    olds = ", ".join(f"'{old}'" for old in old_kinds)
    return f"""
        UPDATE metric_result SET
            target = CASE target {cases} ELSE target END,
            details = CASE WHEN details ? '{old_key}'
                THEN (details - '{old_key}') || jsonb_build_object('{new_key}', details -> '{old_key}')
                ELSE details END
        WHERE id IN (
            SELECT id FROM metric_result
            WHERE {_RESULT_SCOPE}
              AND (target IN ({olds}) OR (details IS NOT NULL AND details ? '{old_key}'))
            LIMIT :limit
        )
    """


def _annotation_sql(old: str, new: str, old_word: str, new_word: str) -> str:
    return f"""
        UPDATE annotation SET target_type = '{new}',
            target_reference = regexp_replace(target_reference, '^{old_word}', '{new_word}', 'i')
        WHERE id IN (
            SELECT id FROM annotation WHERE {_RESULT_SCOPE} AND target_type = '{old}'
            LIMIT :limit
        )
    """


def _walk_scope(conn, scope: Dict[str, Any], up: bool) -> Dict[str, int]:
    target = upgrade_target if up else downgrade_target
    counts = {
        "test": _test_rows(conn, scope, upgrade_test if up else downgrade_test),
        "metric": _json_rows(
            conn, scope, "metric", {"config": lambda c: upgrade_metric_config(c, target)}
        ),
        "saved_target": _json_rows(conn, scope, "saved_target", {"target": target}),
        "test_run": _json_rows(
            conn, scope, "test_run", {"run_config": lambda c: upgrade_run_config(c, target)}
        ),
        "test_run_schedule": _json_rows(
            conn,
            scope,
            "test_run_schedule",
            {"run_config": lambda c: upgrade_run_config(c, target)},
        ),
        "architect_session": _json_rows(
            conn, scope, "architect_session", {"plan_data": lambda p: upgrade_plan(p, target)}
        ),
    }
    if up:
        counts["test_result"] = _json_rows(
            conn, scope, "test_result", {"test_spec": upgrade_spec, "test_output": upgrade_output}
        )
        counts["metric_result"] = _sql_batches(
            conn, scope, _metric_result_sql(RENAMED_KINDS, "turn", "reply")
        )
        counts["annotation"] = _sql_batches(
            conn, scope, _annotation_sql("turn", "reply", "Turn", "Reply")
        )
    else:
        counts["metric_result"] = _sql_batches(
            conn, scope, _metric_result_sql(_OLD_KINDS, "reply", "turn")
        )
        counts["annotation"] = _sql_batches(
            conn, scope, _annotation_sql("reply", "turn", "Reply", "Turn")
        )
    return counts


_UNBIND = sa.text("""
    SELECT set_config('app.current_organization', '', false),
           set_config('app.current_project', '', false)
""")


def migrate(conn, page_size: int = _PAGE_SIZE, up: bool = True) -> Dict[str, int]:
    """Convert every scope's rows; returns how many rows of each table changed."""
    totals: Dict[str, int] = {}
    try:
        for org_id, project_id in iter_tenant_scopes(conn, local=False):
            scope = {"org_id": org_id, "project_id": project_id, "limit": page_size}
            for table, count in _walk_scope(conn, scope, up).items():
                totals[table] = totals.get(table, 0) + count
    finally:
        conn.execute(_UNBIND)
    logger.info("Rows written as messages: %s" if up else "Rows written as turns: %s", totals)
    return totals


def revert(conn, page_size: int = _PAGE_SIZE) -> Dict[str, int]:
    return migrate(conn, page_size, up=False)


@contextmanager
def _autocommit_with_lock_timeout() -> Iterator[sa.engine.Connection]:
    with op.get_context().autocommit_block():
        conn = op.get_bind()
        conn.execute(sa.text(f"SET lock_timeout = '{_LOCK_TIMEOUT}'"))
        try:
            yield conn
        finally:
            conn.execute(sa.text("RESET lock_timeout"))


def upgrade() -> None:
    schema_upgrade(op.get_bind())
    with _autocommit_with_lock_timeout() as conn:
        migrate(conn)


def downgrade() -> None:
    with _autocommit_with_lock_timeout() as conn:
        revert(conn)
    schema_downgrade(op.get_bind())
