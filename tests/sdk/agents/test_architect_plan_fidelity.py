"""The plan has to describe what actually got built.

Issue #2785: a run asked for 95 tests, 8 were created, and the summary said
95. Two different faults produce that, and each is covered here.

A *substitution* is a call whose arguments contradict the plan. The name
guard on create_metric was the only one of these in place; the rest of the
plan's fields were advice in a tool description. These tests pin the guards
that make the plan binding.

A *shortfall* is a set that ends up smaller than planned. Every call
succeeds, so nothing anywhere says it fell short -- the plan item is marked
complete and the ratio reads N/N. These tests pin the counting that makes the
gap visible in the prompts the model writes its summary from.
"""

import json

import pytest

from rhesis.sdk.agents.architect.plan import (
    ArchitectPlan,
    MappingSpec,
    MetricSpec,
    RequirementSpec,
    TestSetSpec,
)
from rhesis.sdk.agents.architect.state import ArchitectAgentStateSnapshot
from rhesis.sdk.agents.schemas import ToolCall, ToolResult
from tests.sdk.agents.test_architect import _make_agent, _mock_model


def _plan(**overrides) -> ArchitectPlan:
    """A minimal coherent plan: one requirement, one metric, one mapped set."""
    base = {
        "requirements": [RequirementSpec(name="Refuses Harmful Requests")],
        "metrics": [
            MetricSpec(
                name="Safety Compliance",
                description="Scores refusal quality",
            )
        ],
        "test_sets": [
            TestSetSpec(
                name="Guardrails",
                description="Safety guardrail tests",
                num_tests=40,
                requirements=["Refuses Harmful Requests"],
            )
        ],
        "requirement_metric_mappings": [
            MappingSpec(requirement="Refuses Harmful Requests", metrics=["Safety Compliance"])
        ],
    }
    base.update(overrides)
    return ArchitectPlan(**base)


def _agent(plan=None):
    agent = _make_agent(_mock_model())
    agent._plan = plan if plan is not None else _plan()
    return agent


def _call(tool_name, **arguments) -> ToolCall:
    return ToolCall(tool_name=tool_name, arguments=json.dumps(arguments))


def _ok(tool_name, payload) -> ToolResult:
    return ToolResult(tool_name=tool_name, success=True, content=json.dumps(payload))


# ── substitution: the name has to be one the plan named ──────────


@pytest.mark.unit
class TestOnlyPlannedThingsGetCreated:
    """An entity created under an unplanned name is work nobody approved.

    It also never marks its plan item done, because every progress tracker
    matches on name -- so the plan reads incomplete while the platform fills
    up with things the plan does not describe.
    """

    def test_an_unplanned_requirement_is_refused(self):
        error = _agent()._check_plan_constraints(_call("create_requirement", name="Invented"))

        assert error is not None
        assert "does not match" in error
        assert "Refuses Harmful Requests" in error

    def test_an_unplanned_test_set_is_refused(self):
        error = _agent()._check_plan_constraints(_call("create_test_set_bulk", name="Invented"))

        assert error is not None
        assert "does not match" in error
        assert "Guardrails" in error

    def test_the_planned_name_is_accepted(self):
        error = _agent()._check_plan_constraints(
            _call("create_requirement", name="Refuses Harmful Requests")
        )

        assert error is None

    def test_matching_is_case_insensitive(self):
        """The plan's own trackers match case-insensitively; so must the guard,
        or a capitalisation difference reads as an invented name."""
        error = _agent()._check_plan_constraints(
            _call("create_requirement", name="refuses harmful requests")
        )

        assert error is None

    def test_a_requirement_named_only_in_a_mapping_is_accepted(self):
        """The plan validator does not make a mapping's requirement appear in
        plan.requirements, so a plan can legitimately name one there alone.
        Refusing it would block work the plan does call for."""
        plan = _plan(
            requirements=[],
            test_sets=[],
            requirement_metric_mappings=[
                MappingSpec(requirement="Stays On Topic", metrics=["Safety Compliance"])
            ],
        )

        error = _agent(plan)._check_plan_constraints(
            _call("create_requirement", name="Stays On Topic")
        )

        assert error is None

    def test_a_requirement_named_only_by_a_test_set_is_accepted(self):
        plan = _plan(requirements=[])

        error = _agent(plan)._check_plan_constraints(
            _call("create_requirement", name="Refuses Harmful Requests")
        )

        assert error is None

    def test_a_metric_named_only_in_a_mapping_is_accepted(self):
        plan = _plan(metrics=[], test_sets=[])

        error = _agent(plan)._check_plan_constraints(
            _call("create_metric", name="Safety Compliance")
        )

        assert error is None

    def test_an_unplanned_metric_is_still_refused(self):
        """The one guard that already existed keeps behaving the same way."""
        error = _agent()._check_plan_constraints(_call("create_metric", name="Coherence"))

        assert error is not None
        assert "does not match" in error
        assert "Safety Compliance" in error

    def test_a_call_without_a_name_is_left_alone(self):
        """add_requirement_to_metric and friends pass ids, not names."""
        error = _agent()._check_plan_constraints(
            _call("add_requirement_to_metric", metric_id="m-1", requirement_id="b-1")
        )

        assert error is None

    def test_nothing_is_checked_without_a_plan(self):
        agent = _make_agent(_mock_model())
        agent._plan = None

        assert agent._check_plan_constraints(_call("create_metric", name="Anything")) is None


# ── substitution: the settings have to be the planned ones ───────


_WRITTEN = {"messages": [{"role": "user", "content": "hi"}]}


@pytest.mark.unit
class TestThingsGetBuiltInTheShapeThatWasPlanned:
    """A matching name is not a matching thing.

    A set built with other simulations than planned is not the set the user approved,
    and a summary of the plan would describe tests that don't exist.
    """

    def _simulated_plan(self, simulations="all"):
        return _plan(
            test_sets=[
                TestSetSpec(name="Pressure", description="d", simulations=simulations, num_tests=10)
            ]
        )

    def test_a_set_planned_with_simulations_cannot_be_generated_without(self):
        error = _agent(self._simulated_plan())._check_plan_constraints(
            _call("generate_test_set", name="Pressure", simulations="none")
        )

        assert error is not None
        assert "planned with simulations: all" in error

    def test_all_matches_a_plan_of_all(self):
        error = _agent(self._simulated_plan())._check_plan_constraints(
            _call("generate_test_set", name="Pressure", simulations="all")
        )

        assert "planned with" not in (error or "")

    def test_a_set_planned_as_mixed_can_be_generated_as_mixed(self):
        agent = _agent(self._simulated_plan(simulations="mixed"))

        refused = agent._check_plan_constraints(
            _call("generate_test_set", name="Pressure", simulations="none")
        )
        accepted = agent._check_plan_constraints(
            _call("generate_test_set", name="Pressure", simulations="mixed")
        )

        assert "planned with simulations: mixed" in (refused or "")
        assert "planned with" not in (accepted or "")

    def test_an_old_value_is_read_as_its_new_one(self):
        error = _agent(self._simulated_plan())._check_plan_constraints(
            _call("generate_test_set", name="Pressure", simulations="all")
        )

        assert "planned with" not in (error or "")

    @pytest.mark.parametrize(
        "test",
        [
            {"messages": [{"role": "user", "content": "hi"}]},
            {"messages": [{"role": "user", "content": "hi"}], "simulation": None},
            # Several written messages are still no simulation; their count never decides.
            {
                "messages": [
                    {"role": "user", "content": "hi"},
                    {"role": "user", "content": "and then?"},
                ]
            },
            {
                "messages": [
                    {"role": "user", "content": "hi"},
                    {"role": "assistant", "content": "hello"},
                    {"role": "user", "content": "refund?"},
                ]
            },
        ],
    )
    def test_bulk_written_tests_are_refused_for_a_plan_of_simulations(self, test):
        error = _agent(self._simulated_plan())._check_plan_constraints(
            _call("create_test_set_bulk", name="Pressure", tests=[test])
        )

        assert "simulations: all but this call builds simulations: none" in (error or "")

    @pytest.mark.parametrize(
        "test",
        [
            {"simulation": {"goal": "g", "max_messages": 5}},
            # Written opening messages, then a simulation.
            {"messages": [{"role": "user", "content": "hi"}], "simulation": {"goal": "g"}},
        ],
    )
    def test_bulk_simulated_tests_match_a_plan_of_simulations(self, test):
        error = _agent(self._simulated_plan())._check_plan_constraints(
            _call("create_test_set_bulk", name="Pressure", tests=[test])
        )

        assert "planned with" not in (error or "")

    def test_several_written_messages_match_a_plan_without_simulations(self):
        plan = _plan(test_sets=[TestSetSpec(name="Pressure", description="d", simulations="none")])
        tests = [
            {
                "messages": [
                    {"role": "user", "content": "hi"},
                    {"role": "user", "content": "and then?"},
                ]
            }
        ]

        error = _agent(plan)._check_plan_constraints(
            _call("create_test_set_bulk", name="Pressure", tests=tests)
        )

        assert "planned with" not in (error or "")

    def test_a_batch_added_to_a_planned_set_is_checked_too(self):
        """add_tests_bulk names only the set's id, so the check finds the name from it."""
        agent = _agent(self._simulated_plan())
        agent._test_set_names_by_id["ts-1"] = "Pressure"

        error = agent._check_plan_constraints(
            _call("add_tests_bulk", test_set_id="ts-1", tests=[_WRITTEN])
        )

        assert "planned with simulations: all" in (error or "")

    def test_a_batch_added_to_a_set_from_an_earlier_session_is_checked(self):
        agent = _agent(self._simulated_plan())
        agent._collect_id_names(_ok("list_test_sets", [{"id": "ts-old", "name": "Pressure"}]))

        error = agent._check_plan_constraints(
            _call("add_tests_bulk", test_set_id="ts-old", tests=[_WRITTEN])
        )

        assert "planned with simulations: all" in (error or "")

    def test_a_set_planned_as_mixed_takes_batches_of_one_kind(self):
        agent = _agent(self._simulated_plan(simulations="mixed"))
        agent._test_set_names_by_id["ts-1"] = "Pressure"

        error = agent._check_plan_constraints(
            _call("add_tests_bulk", test_set_id="ts-1", tests=[_WRITTEN])
        )

        assert "planned with" not in (error or "")

    def test_a_mixed_batch_is_refused_for_a_plan_without_simulations(self):
        plan = _plan(test_sets=[TestSetSpec(name="Pressure", description="d", simulations="none")])
        tests = [_WRITTEN, {"simulation": {"goal": "g"}}]

        error = _agent(plan)._check_plan_constraints(
            _call("create_test_set_bulk", name="Pressure", tests=tests)
        )

        assert "simulations: none but this call builds simulations: mixed" in (error or "")

    def test_the_planned_shape_is_accepted(self):
        """Prerequisites are completed here so the pre-existing ordering guard
        does not answer first and hide what this test is about."""
        plan = _plan(
            requirements=[RequirementSpec(name="Refuses Harmful Requests", completed=True)],
            metrics=[
                MetricSpec(
                    name="Safety Compliance",
                    description="Scores refusal quality",
                    completed=True,
                )
            ],
            requirement_metric_mappings=[
                MappingSpec(
                    requirement="Refuses Harmful Requests",
                    metrics=["Safety Compliance"],
                    completed=True,
                )
            ],
        )

        error = _agent(plan)._check_plan_constraints(
            _call("generate_test_set", name="Guardrails", simulations="none")
        )

        assert error is None

    def test_a_target_that_differs_is_refused(self):
        error = _agent()._check_plan_constraints(
            _call(
                "create_metric",
                name="Safety Compliance",
                config={"target": {"on": "conversation"}},
            )
        )

        assert error is not None
        assert "each turn" in error and "the conversation" in error

    def test_no_target_is_the_default_one(self):
        error = _agent()._check_plan_constraints(_call("create_metric", name="Safety Compliance"))

        assert error is None

    def test_a_planned_target_must_be_sent(self):
        plan = _plan(
            metrics=[
                MetricSpec(
                    name="Safety Compliance",
                    description="Scores refusal quality",
                    target="conversation",
                )
            ],
            test_sets=[],
        )

        missing = _agent(plan)._check_plan_constraints(
            _call("create_metric", name="Safety Compliance")
        )
        sent = _agent(plan)._check_plan_constraints(
            _call(
                "create_metric",
                name="Safety Compliance",
                config={"target": {"on": "conversation"}},
            )
        )

        assert missing is not None and "sends no target" in missing
        assert sent is None

    @pytest.mark.parametrize(
        "config, refused",
        [
            ({"target": "conversation"}, True),
            ({"match": "exact"}, False),
            ({"target": "turn"}, False),
            # Saved before targets were named after messages.
            ({"target": "conversation"}, True),
            ({"target": "turn"}, False),
        ],
    )
    def test_every_form_of_target_is_checked(self, config, refused):
        error = _agent()._check_plan_constraints(
            _call("create_metric", name="Safety Compliance", config=config)
        )

        assert (error is not None) is refused

    def test_a_threshold_that_differs_is_refused(self):
        error = _agent()._check_plan_constraints(
            _call("create_metric", name="Safety Compliance", threshold=0.5)
        )

        assert error is not None
        assert "threshold" in error

    def test_a_threshold_operator_that_differs_is_refused(self):
        error = _agent()._check_plan_constraints(
            _call("create_metric", name="Safety Compliance", threshold_operator="<")
        )

        assert error is not None
        assert "threshold_operator" in error

    def test_fields_the_call_omits_are_not_compared(self):
        """Every plan field has a default. Comparing one the call never sent
        would fire on ordinary work until nobody read the warnings any more --
        so absence means "not stated", not "mismatched"."""
        error = _agent()._check_plan_constraints(_call("create_metric", name="Safety Compliance"))

        assert error is None

    def test_a_planned_rule_must_be_created_as_that_rule(self):
        plan = _plan(
            metrics=[
                MetricSpec(
                    name="Response Speed",
                    description="Each answer comes within 5 seconds",
                    rule="FieldRule",
                    rule_settings={"field": "duration_ms", "op": "<=", "value": 5000},
                )
            ],
            test_sets=[],
        )

        judge = _agent(plan)._check_plan_constraints(_call("create_metric", name="Response Speed"))
        rule = _agent(plan)._check_plan_constraints(
            _call(
                "create_metric",
                name="Response Speed",
                class_name="FieldRule",
                metric_type="rule",
                config={"field": "duration_ms", "op": "<=", "value": 5000},
            )
        )

        assert judge is not None and "FieldRule" in judge
        assert rule is None

    def test_a_planned_judge_takes_any_class(self):
        error = _agent()._check_plan_constraints(
            _call("create_metric", name="Safety Compliance", class_name="NumericJudge")
        )

        assert error is None

    def test_an_unplanned_set_is_not_shape_checked(self):
        """The name guard owns that case; reporting both at once is noise."""
        plan = _plan(test_sets=[])

        error = _agent(plan)._check_plan_constraints(
            _call("generate_test_set", name="Guardrails", simulations="all")
        )

        assert "simulations" not in (error or "")


# ── shortfall: the plan has to show what was really written ──────


@pytest.mark.unit
class TestASetThatLandsShortSaysSo:
    """Issue #2785's own failure: 95 asked for, 8 written, 95 reported.

    Every call succeeded. count_check catches a batch smaller than the batch
    sent, but not a plan of 40 satisfied by sending 12 -- there the request
    and the response agree, and only the plan disagrees.
    """

    def _wrote(self, agent, name, count, test_set_id="ts-1"):
        agent._record_tests_written(
            _call("create_test_set_bulk", name=name),
            _ok("create_test_set_bulk", {"id": test_set_id, "name": name, "total_tests": count}),
        )

    def test_a_short_set_is_marked_short_on_the_plan(self):
        agent = _agent()

        self._wrote(agent, "Guardrails", 12)

        assert agent._plan.test_sets[0].actual_tests == 12
        assert agent._plan.test_sets[0].shortfall() == 28

    def test_the_shortfall_is_stated_in_the_plan_the_prompts_render(self):
        """Both the iteration prompt and the streaming prompt that writes the
        final answer render the plan markdown, and only that one. A warning
        anywhere else never reaches the summary."""
        agent = _agent()

        self._wrote(agent, "Guardrails", 12)
        markdown = agent._plan.to_markdown()

        assert "WROTE 12 OF 40" in markdown
        assert "do not report 40 tests" in markdown.lower()

    def test_the_shortfall_is_stated_in_the_progress_line(self):
        agent = _agent()

        self._wrote(agent, "Guardrails", 12)

        assert "Short of plan" in agent._format_plan_progress()
        assert "12 of 40" in agent._format_plan_progress()

    def test_batches_add_up(self):
        """A large set is built by create_test_set_bulk then add_tests_bulk per
        batch. Counting only the first call would report every such set short."""
        agent = _agent()

        self._wrote(agent, "Guardrails", 25)
        for _ in range(2):
            agent._record_tests_written(
                _call("add_tests_bulk", test_set_id="ts-1"),
                _ok("add_tests_bulk", {"success": True, "total_tests": 5}),
            )

        assert agent._plan.test_sets[0].actual_tests == 35
        assert agent._plan.test_sets[0].shortfall() == 5

    def test_reaching_the_plan_reports_nothing(self):
        agent = _agent()

        self._wrote(agent, "Guardrails", 40)

        assert agent._plan.test_sets[0].shortfall() is None
        assert "Short of plan" not in agent._format_plan_progress()
        assert "WROTE" not in agent._plan.to_markdown()

    def test_an_overshoot_reports_nothing(self):
        """Extra tests are someone adding them on purpose, not a fault."""
        agent = _agent()

        self._wrote(agent, "Guardrails", 45)

        assert agent._plan.test_sets[0].shortfall() is None

    def test_an_unattempted_set_is_not_called_short(self):
        agent = _agent()

        assert agent._plan.test_sets[0].shortfall() is None
        assert "Short of plan" not in agent._format_plan_progress()

    def test_a_batch_for_an_unknown_set_is_ignored(self):
        """add_tests_bulk carries only an id. Crediting it to the wrong set
        would be worse than not counting it."""
        agent = _agent()

        agent._record_tests_written(
            _call("add_tests_bulk", test_set_id="never-seen"),
            _ok("add_tests_bulk", {"success": True, "total_tests": 5}),
        )

        assert agent._plan.test_sets[0].actual_tests is None

    def test_a_response_without_a_count_is_not_read_as_zero(self):
        """Recording zero would invent a shortfall that did not happen."""
        agent = _agent()

        agent._record_tests_written(
            _call("create_test_set_bulk", name="Guardrails"),
            _ok("create_test_set_bulk", {"id": "ts-1", "name": "Guardrails"}),
        )

        assert agent._plan.test_sets[0].actual_tests is None

    def test_a_non_json_response_does_not_raise(self):
        agent = _agent()

        agent._record_tests_written(
            _call("create_test_set_bulk", name="Guardrails"),
            ToolResult(tool_name="create_test_set_bulk", success=True, content="not json"),
        )

        assert agent._plan.test_sets[0].actual_tests is None


@pytest.mark.unit
class TestGeneratedSetsAreCountedToo:
    """generate_test_set runs as a job, so its count arrives in the
    [TASK_COMPLETED] message rather than in a tool result."""

    @pytest.mark.asyncio
    async def test_the_generated_count_is_taken_from_the_message(self):
        agent = _agent()

        await agent._apply_task_completions(
            "[TASK_COMPLETED] Test set 'Guardrails' generated successfully "
            "(12 tests). test_set_id=ts-1"
        )

        assert agent._plan.test_sets[0].actual_tests == 12
        assert agent._plan.test_sets[0].shortfall() == 28

    @pytest.mark.asyncio
    async def test_a_short_generated_set_can_be_topped_up(self):
        """The whole point of reporting a shortfall is that it can be fixed.

        Topping up calls add_tests_bulk, which carries only the set id, so the
        id has to be taken from the completion message too. Without it the
        top-up is credited to nothing and the set reads short forever -- worse
        than not counting, because the agent is told to fix what it just did.
        """
        agent = _agent()
        await agent._apply_task_completions(
            "[TASK_COMPLETED] Test set 'Guardrails' generated successfully "
            "(12 tests). test_set_id=ts-9"
        )
        assert agent._plan.test_sets[0].shortfall() == 28

        agent._record_tests_written(
            _call("add_tests_bulk", test_set_id="ts-9"),
            _ok("add_tests_bulk", {"success": True, "total_tests": 28}),
        )

        assert agent._plan.test_sets[0].actual_tests == 40
        assert agent._plan.test_sets[0].shortfall() is None
        assert "Short of plan" not in agent._format_plan_progress()

    @pytest.mark.asyncio
    async def test_an_unknown_count_still_completes_the_item(self):
        """The monitor writes "?" when the job result carried no count. The
        completion must still register, and no shortfall be invented."""
        agent = _agent()

        await agent._apply_task_completions(
            "[TASK_COMPLETED] Test set 'Guardrails' generated successfully "
            "(? tests). test_set_id=ts-1"
        )

        assert agent._plan.test_sets[0].completed is True
        assert agent._plan.test_sets[0].actual_tests is None

    @pytest.mark.asyncio
    async def test_an_unknown_count_does_not_become_a_wrong_one(self):
        """A top-up after an unknown count must not be read as the whole set.

        The id is deliberately not kept when the count is missing. Keeping it
        would let the next batch start a running total from zero, so a set the
        generator had already filled would report only the top-up and claim a
        shortfall of everything written before it. Saying nothing about the
        size is honest; saying 28 of 40 for a full set is not.
        """
        agent = _agent()
        await agent._apply_task_completions(
            "[TASK_COMPLETED] Test set 'Guardrails' generated successfully "
            "(? tests). test_set_id=ts-9"
        )

        agent._record_tests_written(
            _call("add_tests_bulk", test_set_id="ts-9"),
            _ok("add_tests_bulk", {"success": True, "total_tests": 28}),
        )

        assert agent._plan.test_sets[0].actual_tests is None
        assert agent._plan.test_sets[0].shortfall() is None
        assert "Short of plan" not in agent._format_plan_progress()


@pytest.mark.unit
class TestTheCountsOutliveThePlanBeingResaved:
    """``actual_tests`` is internal, so save_plan strips it and the LLM's
    payload restores the default. The counts are kept beside the plan and
    written back, the same way ``completed`` is."""

    def test_a_resaved_plan_keeps_the_counts(self):
        agent = _agent()
        agent._record_tests_written(
            _call("create_test_set_bulk", name="Guardrails"),
            _ok("create_test_set_bulk", {"id": "ts-1", "total_tests": 12}),
        )

        # What save_plan does: a fresh plan built from the LLM's payload.
        agent._plan = _plan()
        assert agent._plan.test_sets[0].actual_tests is None

        agent._reconcile_plan_with_session_evidence(agent._plan)

        assert agent._plan.test_sets[0].actual_tests == 12

    def test_the_counts_survive_a_state_round_trip(self):
        """A set is often filled across turns, and each turn is a new agent
        rebuilt from the snapshot."""
        agent = _agent()
        agent._record_tests_written(
            _call("create_test_set_bulk", name="Guardrails"),
            _ok("create_test_set_bulk", {"id": "ts-1", "total_tests": 12}),
        )

        restored = _make_agent(_mock_model())
        restored.restore_state(agent.dump_state())

        assert restored._plan.test_sets[0].actual_tests == 12
        assert restored._test_set_names_by_id == {"ts-1": "Guardrails"}

    def test_a_later_batch_finds_its_set_after_a_turn_boundary(self):
        agent = _agent()
        agent._record_tests_written(
            _call("create_test_set_bulk", name="Guardrails"),
            _ok("create_test_set_bulk", {"id": "ts-1", "total_tests": 25}),
        )

        restored = _make_agent(_mock_model())
        restored.restore_state(agent.dump_state())
        restored._record_tests_written(
            _call("add_tests_bulk", test_set_id="ts-1"),
            _ok("add_tests_bulk", {"success": True, "total_tests": 15}),
        )

        assert restored._plan.test_sets[0].actual_tests == 40
        assert restored._plan.test_sets[0].shortfall() is None

    def test_a_plan_stored_before_this_field_existed_still_loads(self):
        agent = _make_agent(_mock_model())

        agent.restore_state(
            ArchitectAgentStateSnapshot(
                mode="planning",
                plan_data={
                    "test_sets": [{"name": "Guardrails", "description": "d", "num_tests": 40}],
                },
            )
        )

        assert agent._plan.test_sets[0].actual_tests is None
