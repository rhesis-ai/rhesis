"""Copies between a source and target on either side of the unified-tests change."""

import pytest
from conftest import World, assert_in_sync, by_name, target_test
from fake_rhesis import Crash, Shape
from project_migrate.api import Abort

FUTURE = "2099-01-01T09:00:00+00:00"


def test_a_copy_settles_between_any_versions(any_world, tmp_path):
    snap = any_world.snapshot()
    any_world.run(snap)
    assert_in_sync(any_world, snap)
    before = any_world.dst.writes
    any_world.run(snap)
    assert any_world.dst.writes == before
    # Without the state file, every test is matched again by its fingerprint.
    report = any_world.run(snap, dry=True, state_path=tmp_path / "lost.json")
    assert report.pending_work() == 0, report.render()


@pytest.mark.parametrize("src_shape", list(Shape))
def test_a_new_target_gets_sets_and_tests_without_a_type(tmp_path, src_shape):
    world = World(tmp_path, src_shape, Shape.NEW)
    world.run(world.snapshot())
    names = {r["type_name"] for r in world.dst.db["type_lookups"].values()}
    assert not names & {"TestType", "TestSetType"}
    assert all("test_set_type_id" not in s for s in world.rows("test_sets"))
    assert all("test_type_id" not in t and "prompt_id" not in t for t in world.rows("tests"))


def test_an_old_target_is_refused_before_anything_is_written(tmp_path):
    world = World(tmp_path, Shape.NEW, Shape.OLD)
    with pytest.raises(Abort, match="upgrade it first"):
        world.run(world.snapshot())
    assert world.dst.writes == 0


def _user(content: str) -> dict:
    return {"role": "user", "content": content, "files": []}


def _reply(response: str | None) -> dict:
    return {"response": response, "tool_calls": None}


def _add_rich_tests(world: World) -> dict:
    """Tests the old shape can't hold: several messages, history, messages before a
    simulation, calls expected of the whole test and the test's own metrics."""
    pid, src = world.seed["project_id"], world.src
    scripted = src.insert(
        "tests", project_id=pid,
        messages=[
            _user("Hi"),
            {"role": "assistant", "content": "Hello, how can I help?", "files": []},
            {**_user("Refund order 7"), "files": ["f-1", "f-2"]},
            _user("Thanks"),
        ],
        simulation=None,
        expect={"tool_calls": [{"name": "refund"}], "replies": [
            _reply(None), _reply("Refund started"), _reply("You're welcome")]},
        metrics=[{"id": "8d6f3a52-1d36-4b44-9c55-3c9c3a1f0e11", "name": "Says sorry",
                  "class_name": "NumericJudge", "evaluation_prompt": "Apologises?",
                  "parameters": {"model_id": "source-model", "judge_input": "last_turn"}}],
        origin="trace", language_code="fr",
    )  # fmt: skip
    simulated = src.insert(
        "tests", project_id=pid,
        messages=[_user("I was charged twice")],
        simulation={"goal": "Get the double charge refunded", "restrictions": "No promises",
                    "instructions": None, "scenario": "An angry customer", "min_messages": None,
                    "max_messages": 6, "contract": {"required_criteria": ["Refunds it"]}},
        expect={"tool_calls": None, "replies": []},
        metrics=[],
    )  # fmt: skip
    src.set_tests[world.seed["sets"][0]] += [scripted["id"], simulated["id"]]
    return {"scripted": scripted, "simulated": simulated}


def _copy_of(world: World, src_row: dict) -> dict:
    return next(
        t
        for t in world.rows("tests")
        if world.dst.spec(t)["messages"][:1] == src_row["messages"][:1]
    )


def test_the_whole_test_shape_is_copied_between_new_versions(tmp_path):
    world = World(tmp_path, Shape.NEW, Shape.NEW)
    rich = _add_rich_tests(world)
    snap = world.snapshot()
    report = world.run(snap)
    for src_row in rich.values():
        copy = world.dst.spec(_copy_of(world, src_row))
        want = {k: src_row[k] for k in ("messages", "simulation", "expect", "metrics")}
        want["messages"] = [{**x, "files": []} for x in want["messages"]]
        # Model ids are per instance, so the target's default model judges.
        want["metrics"] = [
            {**x, "parameters": {"judge_input": "last_turn"}} if x.get("parameters") else x
            for x in want["metrics"]
        ]
        assert copy == want
    copied = _copy_of(world, rich["scripted"])
    assert (copied["origin"], copied["language_code"]) == ("trace", "fr")
    assert any("2 file(s) on test messages" in n for n in report.notes)
    assert world.run(snap, dry=True).pending_work() == 0


def test_metrics_attached_to_a_test_are_copied_and_kept_in_step(tmp_path):
    world = World(tmp_path, Shape.NEW, Shape.NEW)
    rich = _add_rich_tests(world)
    src = world.src.db["metrics"]
    own = next(m["id"] for m in src.values() if m.get("project_id"))
    builtin = next(
        m["id"]
        for m in src.values()
        if not m.get("project_id") and m["class_name"].startswith("DeepEval")
    )
    world.src.db["tests"][rich["scripted"]["id"]]["attached_metric_ids"] = [own, builtin]
    snap = world.snapshot()
    world.run(snap)

    copied = _copy_of(world, rich["scripted"])["attached_metric_ids"]
    names = {world.dst.db["metrics"][mid]["name"] for mid in copied}
    assert names == {src[own]["name"], src[builtin]["name"]}
    assert not set(copied) & set(src), "the target's own ids"
    assert world.run(snap, dry=True).pending_work() == 0

    edited = next(t for t in snap["tests"] if t["id"] == rich["scripted"]["id"])
    edited["attached_metric_ids"] = []
    world.run(snap)
    assert _copy_of(world, rich["scripted"])["attached_metric_ids"] == []


def test_an_expected_reply_changed_on_the_source_is_updated(tmp_path):
    world = World(tmp_path, Shape.NEW, Shape.NEW)
    rich = _add_rich_tests(world)
    snap = world.snapshot()
    world.run(snap)
    edited = next(t for t in snap["tests"] if t["id"] == rich["scripted"]["id"])
    edited["expect"]["replies"][2]["response"] = "Glad to help"
    report = world.run(snap)
    assert report.rows["test"]["update"] == 1
    put = [b for method, path, b in world.dst.log if method == "PUT" and "/tests/" in path]
    assert list(put[-1]) == ["expect"]
    copy = world.dst.spec(_copy_of(world, rich["scripted"]))
    assert len(copy["messages"]) == 4, "the rest of the shape is kept"
    assert copy["expect"]["replies"][2]["response"] == "Glad to help"
    assert world.run(snap, dry=True).pending_work() == 0


def test_an_unclear_create_of_a_test_sent_as_messages_is_adopted(tmp_path):
    world = World(tmp_path, Shape.NEW, Shape.NEW)
    world.dst.fail("POST", "^/tests/$", "commit_then_drop")
    snap = world.snapshot()
    report = world.run(snap)
    assert report.rows["test"]["adopt"] == 1
    assert_in_sync(world, snap)


def test_a_category_becomes_the_first_topic_level_on_a_new_target(tmp_path):
    world = World(tmp_path, Shape.OLD, Shape.NEW)
    pid = world.seed["project_id"]
    category = next(iter(world.src.db["categories"]))
    prompt = world.src.insert("prompts", project_id=pid, content="no topic", language_code="en")
    world.src.insert("tests", project_id=pid, prompt_id=prompt["id"], category_id=category)
    snap = world.snapshot()
    world.run(snap)

    def topic(content: str) -> str | None:
        test = target_test(world, content)
        return world.dst.db["topics"][test["topic_id"]]["name"] if test.get("topic_id") else None

    assert topic("question 0") == "Harmful › Billing"
    assert topic("question 1") == "Harmful › Refunds"
    assert topic("question 2") == "Billing"
    assert topic("no topic") == "Harmful"
    assert world.run(snap, dry=True).pending_work() == 0
    lost = world.run(snap, dry=True, state_path=tmp_path / "lost.json")
    assert lost.pending_work() == 0, lost.render()


def test_expected_calls_in_an_old_config_go_on_the_reply_on_a_new_target(tmp_path):
    world = World(tmp_path, Shape.OLD, Shape.NEW)
    calls = [{"name": "lookup", "arguments": None}]
    world.src.db["tests"][world.seed["tests"][3]]["test_configuration"] = {
        "expected_tool_calls": calls
    }
    snap = world.snapshot()
    world.run(snap)
    copied = target_test(world, "question 3")
    assert world.dst.spec(copied)["expect"]["replies"][0]["tool_calls"] == [{"name": "lookup"}]
    lost = world.run(snap, dry=True, state_path=tmp_path / "lost.json")
    assert lost.pending_work() == 0, lost.render()


def test_an_old_multi_turn_config_with_blank_fields_settles(tmp_path):
    world = World(tmp_path, Shape.OLD, Shape.NEW)
    config = {"goal": "Get a refund", "instructions": "", "scenario": "  ", "max_turns": None}
    world.src.db["tests"][world.seed["multi_turn"]]["test_configuration"] = config
    snap = world.snapshot()
    world.run(snap)
    copied = next(t for t in world.rows("tests") if t["simulation"] is not None)
    assert copied["simulation"]["goal"] == "Get a refund"
    assert copied["simulation"]["max_messages"] == 10
    assert world.run(snap, dry=True).pending_work() == 0


def test_an_old_prompt_next_to_a_goal_is_a_message_then_the_simulation(tmp_path):
    world = World(tmp_path, Shape.OLD, Shape.NEW)
    world.src.db["tests"][world.seed["tests"][4]]["test_configuration"] = {
        "goal": "Get a refund",
        "expected_tool_calls_per_turn": [[{"name": "lookup"}], None, [{"name": "refund"}]],
    }
    snap = world.snapshot()
    world.run(snap)
    copied = target_test(world, "question 4")
    assert copied["messages"] == [_user("question 4")]
    assert copied["simulation"]["goal"] == "Get a refund"
    assert copied["simulation"]["max_messages"] == 10
    assert copied["expect"] == {
        "tool_calls": [{"name": "lookup"}, {"name": "refund"}],
        "replies": [_reply("expected: question 4")],
    }
    lost = world.run(snap, dry=True, state_path=tmp_path / "lost.json")
    assert lost.pending_work() == 0, lost.render()


def test_an_old_multi_turn_test_without_a_goal_is_skipped(tmp_path):
    world = World(tmp_path, Shape.OLD, Shape.NEW)
    world.src.db["tests"][world.seed["multi_turn"]]["test_configuration"] = None
    report = world.run(world.snapshot())
    assert report.rows["test"]["skipped"] == 1
    assert any("no prompt and no goal" in n for n in report.notes)
    assert len(world.rows("tests")) == 9


# ---- schedules ---------------------------------------------------------------------------


def _add_schedules(world: World) -> None:
    core = world.seed["sets"][0]
    chat = next(e for e in world.src.db["endpoints"].values() if e["name"] == "Chat API")
    grounded = next(m for m in world.src.db["metrics"].values() if m["name"] == "Grounded")
    run_config = {
        "execution_mode": "Sequential",
        "metrics": [{"id": grounded["id"], "name": "Grounded"}],
    }
    world.src.add_schedule(
        core, chat["id"], "Nightly", cron="0 2 * * *", notify="always", run_config=run_config
    )
    world.src.add_schedule(core, chat["id"], "Launch day", run_at=FUTURE)
    world.src.add_schedule(core, chat["id"], "Done", run_at="2020-01-01T00:00:00+00:00",
                           status="Finished")  # fmt: skip
    world.src.add_schedule(core, chat["id"], "Tagged", cron="0 3 * * *",
                           run_config={"tests_tagged": ["smoke"]})  # fmt: skip


def _scheduled_world(path) -> World:
    world = World(path, Shape.NEW, Shape.NEW)
    _add_schedules(world)
    return world


@pytest.fixture
def scheduled(tmp_path) -> World:
    return _scheduled_world(tmp_path)


def test_schedules_are_copied_paused(scheduled):
    snap = scheduled.snapshot()
    report = scheduled.run(snap)
    rows = {r["name"]: r for r in scheduled.dst.schedules.values()}
    assert set(rows) == {"Nightly", "Launch day"}
    assert {r["status"] for r in rows.values()} == {"Paused"}
    nightly = rows["Nightly"]
    assert nightly["test_set_id"] == by_name(scheduled, "test_sets", "Core")["id"]
    assert nightly["endpoint_id"] == by_name(scheduled, "endpoints", "Chat API")["id"]
    assert (nightly["cron"], nightly["notify"]) == ("0 2 * * *", "always")
    grounded = by_name(scheduled, "metrics", "Grounded")["id"]
    assert nightly["run_config"] == {
        "execution_mode": "Sequential",
        "metrics": [{"id": grounded, "name": "Grounded"}],
    }
    assert report.rows["test run schedule"] == {"create": 2, "skipped": 2}
    assert any("'Tagged' was not copied" in n for n in report.notes)
    assert scheduled.run(snap, dry=True).pending_work() == 0


def test_a_resumed_copy_is_left_running_and_edits_are_patched(scheduled):
    snap = scheduled.snapshot()
    scheduled.run(snap)
    copy = next(r for r in scheduled.dst.schedules.values() if r["name"] == "Nightly")
    copy["status"] = "Scheduled"
    next(s for s in snap["schedules"] if s["name"] == "Nightly")["cron"] = "0 4 * * *"
    report = scheduled.run(snap)
    assert report.rows["test run schedule"]["update"] == 1
    assert (copy["cron"], copy["status"]) == ("0 4 * * *", "Scheduled")


def test_a_schedule_created_before_a_crash_is_paused_on_resume(tmp_path):
    probe = _scheduled_world(tmp_path / "probe")
    probe.run(probe.snapshot())
    writes = [path for method, path, _ in probe.dst.log if method != "GET"]
    world = _scheduled_world(tmp_path / "crash")
    snap = world.snapshot()
    # Die right after the first schedule's create, before its pause.
    world.dst.crash_after_writes(writes.index("/test_run_schedules/") + 1)
    with pytest.raises(Crash):
        world.run(snap)
    assert [r["status"] for r in world.dst.schedules.values()] == ["Scheduled"]
    world.run(snap)
    assert [r["status"] for r in world.dst.schedules.values()] == ["Paused", "Paused"]


def test_a_target_without_schedules_skips_them(scheduled):
    scheduled.dst.has_schedules_api = False
    report = scheduled.run(scheduled.snapshot())
    assert any("no schedules API" in n for n in report.notes)
    assert "test run schedule" not in report.rows
    assert not scheduled.dst.schedules
