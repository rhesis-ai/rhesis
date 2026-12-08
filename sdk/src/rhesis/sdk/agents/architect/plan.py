"""ArchitectPlan and spec models for test suite configuration."""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_serializer, field_validator, model_validator

from rhesis.sdk.agents.constants import InternalTool, ToolMeta
from rhesis.sdk.metrics.providers.native.configs import JudgeInput
from rhesis.sdk.metrics.targets import TARGETS, Target, TargetKind, preset_of
from rhesis.sdk.synthesizers.content import Content

#: The classes of the metrics that check with no model, sent to create_metric as class_name.
RuleClass = Literal["FieldRule", "ResponseRule", "ToolCallTrajectory"]

ReuseStatus = Literal["reuse", "improve", "new"]


def class_default_target(class_name: Any) -> Optional[TargetKind]:
    """The target the server stores for a built-in class created without one, or None for a
    name that isn't a built-in class (a custom judge, which judges each turn)."""
    if not isinstance(class_name, str):
        return None
    from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory
    from rhesis.sdk.metrics.targets import default_target

    factory = RhesisMetricFactory()
    if class_name not in factory.list_supported_metrics():
        return None
    return default_target(factory.metric_class(class_name))


_TARGET_CHOICES = "; ".join(
    f'"{kind.value}" ({preset.label}): {preset.description}' for kind, preset in TARGETS.items()
)


def _target_schema(schema: Dict[str, Any]) -> None:
    """Offer the bare kind next to the full target, so "tool_call" stays a valid plan."""
    full = {key: schema.pop(key) for key in ("$ref", "allOf") if key in schema}
    # A span target needs conditions, so "span" alone isn't one.
    bare = [kind.value for kind in TARGETS]
    schema["anyOf"] = [{"type": "string", "enum": bare}, full]


# Fields that track execution progress and must never be written by the LLM.
# Referenced by _strip_internal_fields (JSON schema builder) and by
# agent._strip_llm_internal_fields (runtime, on every save_plan).
_INTERNAL_FIELDS: frozenset = frozenset({"completed", "linked_metrics", "actual_tests"})


#: The old test type that stood for conversations, read from plans saved before ``content``.
_OLD_CONVERSATION_TYPE = "multi-turn"


def content_of_test_type(test_type: Any) -> Content:
    """The content an old test type stands for: Multi-Turn tests are conversations."""
    multi = str(test_type).casefold() == _OLD_CONVERSATION_TYPE
    return Content.CONVERSATIONS if multi else Content.QUESTIONS


class ProjectSpec(BaseModel):
    """Specification for a Rhesis project."""

    name: str = Field(description="Project name")
    description: str = Field(description="Project description")
    completed: bool = Field(default=False, description="Whether this project has been created")


class RequirementSpec(BaseModel):
    """Specification for a requirement in the plan."""

    name: str = Field(description="Requirement name")
    description: str = Field(default="", description="What this requirement expects")
    reuse_status: ReuseStatus = Field(
        default="new",
        description="Whether to reuse an existing requirement, or create a new one",
    )
    existing_id: Optional[str] = Field(
        default=None,
        description="ID of the existing requirement when reuse_status is 'reuse'",
    )
    completed: bool = Field(
        default=False, description="Whether this item has been created/resolved"
    )


class TestSetSpec(BaseModel):
    """Specification for a test set within a project."""

    name: str = Field(description="Test set name")
    description: str = Field(description="Detailed test set description")
    short_description: str = Field(default="", description="Brief one-line summary")
    num_tests: int = Field(default=15, description="Number of tests to generate")
    content: Content = Field(
        default=Content.QUESTIONS,
        description=(
            '"questions", "conversations" or "both", as generate_test_set takes it. '
            "Questions are one written turn with an expected answer; conversations are "
            "a goal a simulated user works toward over several turns (context retention, "
            "multi-step tasks, pressure over several turns). If the user asked for "
            "conversations, set this to conversations: it does not default to it."
        ),
    )
    generation_prompt: str = Field(
        default="",
        description="Prompt for test generation",
    )
    requirements: List[str] = Field(
        default_factory=list,
        description="Requirement names this test set targets",
    )
    categories: List[str] = Field(
        default_factory=list,
        description=(
            "Categories to cover; each becomes the first level of a test's "
            'topic path, e.g. "Safety" in "Safety > Jailbreak"'
        ),
    )
    topics: List[str] = Field(
        default_factory=list,
        description="Topic tags for this test set",
    )
    completed: bool = Field(default=False, description="Whether this test set has been generated")
    actual_tests: Optional[int] = Field(
        default=None,
        description=(
            "How many tests were actually written, counted from what the "
            "writes returned (internal progress tracker)"
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _content_from_test_type(cls, data: Any) -> Any:
        # Plans saved before content existed say test_type.
        if isinstance(data, dict) and "content" not in data and "test_type" in data:
            return {**data, "content": content_of_test_type(data["test_type"])}
        return data

    def shortfall(self) -> Optional[int]:
        """How many planned tests are missing, or None if nothing is missing.

        Only a set that came up short is worth flagging. An overshoot is
        someone adding tests on purpose, and an unwritten set (``None``) has
        not been attempted yet.
        """
        if self.actual_tests is None or self.actual_tests >= self.num_tests:
            return None
        return self.num_tests - self.actual_tests


class MetricSpec(BaseModel):
    """Specification for an evaluation metric."""

    name: str = Field(description="Metric name")
    description: str = Field(
        description=(
            "Two to three sentences on what this metric evaluates, on "
            "what part of the output, and why it matters here. Not a "
            "restatement of the name."
        )
    )
    reuse_status: ReuseStatus = Field(
        default="new",
        description="Whether to reuse, improve, or create this metric",
    )
    existing_id: Optional[str] = Field(
        default=None,
        description="ID of the existing metric when reuse_status is 'reuse' or 'improve'",
    )
    evaluation_prompt: str = Field(
        default="",
        description=(
            "The criteria the judge applies, as they will be sent to "
            "create_metric: something a reader could point at in the "
            "output, one bullet per testable clause, and score bands tied "
            "to conditions rather than adverbs. No template placeholders."
        ),
    )
    evaluation_steps: str = Field(
        default="",
        description=(
            "The ordered steps the judge follows, as they will be sent to "
            "create_metric: 4-7 steps, one observable action each, "
            "scoring last. Use the platform step format — 'Step N:' on "
            "its own line, steps joined by a line containing only '---'."
        ),
    )
    reasoning: str = Field(
        default="",
        description=(
            "The reasoning instructions for the judge, as they will be "
            "sent to create_metric: what evidence to quote, which clause "
            "to tie it to, and how to break a tie between score bands. "
            "Not a note about why the metric is in the plan."
        ),
    )
    explanation: str = Field(
        default="",
        description=(
            "What a passing versus failing result means for the system "
            "under test, and what to do about a fail. Two to four "
            "sentences, sent to create_metric as the result explanation."
        ),
    )
    threshold: float = Field(
        default=1.0,
        description="Pass/fail threshold value",
    )
    threshold_operator: str = Field(
        default=">=",
        description="Comparison operator for threshold",
    )
    target: Target = Field(
        default_factory=lambda: Target(on=TargetKind.TURN),
        json_schema_extra=_target_schema,
        description=(
            "What the metric judges, sent to create_metric as config.target. A kind alone "
            f'("{TargetKind.TOOL_CALL.value}") is the short form of '
            f'{{"on": "{TargetKind.TOOL_CALL.value}"}}. '
            '"turn" is the default (a ToolCallTrajectory rule defaults to "run") and judges '
            "every turn of a conversation too; "
            '"conversation" judges a whole conversation and never runs on '
            f"questions. Choices: {_TARGET_CHOICES}. A per-span target also takes "
            'name, within, where, read, aggregate and min_share; "span" picks spans by '
            "where conditions on any attribute (see metric-targets.md)."
        ),
    )
    saved_target: Optional[str] = Field(
        default=None,
        description=(
            "The name of the saved target the metric follows, sent to create_metric as "
            "saved_target_name: one from list_saved_targets that picks the spans this metric "
            "judges, or, when several planned metrics judge the same spans and none does, one "
            "you create first with create_saved_target. target is then that saved target's "
            "target, with this metric's own pass rule (aggregate, min_share). Leave it empty "
            "for a metric with its own target."
        ),
    )
    rule: Optional[RuleClass] = Field(
        default=None,
        description=(
            "Set for a rule, a metric with no model that checks a field of the trace or an "
            "expectation against a fixed value; leave empty for a judge. Sent to "
            'create_metric as class_name, with metric_type "rule" and backend_type "rhesis". '
            "Plan a rule whenever the requirement is a limit or an exact check (answers "
            "within 5 seconds, never calls a tool, stays under a token budget, valid JSON, "
            "equals the expected answer): FieldRule for a field of the trace, ResponseRule "
            "for the expected response, ToolCallTrajectory for the expected tool calls."
        ),
    )
    rule_settings: Dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "A rule's settings, sent to create_metric in config next to the target, such as "
            '{"field": "duration_ms", "op": "<=", "value": 5000} for a FieldRule. See '
            "create_metric's description for every field and operator. Empty for a judge."
        ),
    )
    judge_input: JudgeInput = Field(
        default=JudgeInput.INPUT_OUTPUT,
        description=(
            "What a judge reads, sent to create_metric in config next to the target: "
            '"input_output", or "trace" when the criterion is about the steps the endpoint '
            "took. A judge reading the trace cites the spans its score rests on. Unused by "
            "a rule."
        ),
    )
    completed: bool = Field(
        default=False, description="Whether this metric has been created/resolved"
    )

    @field_validator("target", mode="before")
    @classmethod
    def _coerce_target(cls, value: Any) -> Target:
        # A bare kind ("tool_call") is the short form of {"on": "tool_call"}.
        return Target.coerce(value)

    @field_serializer("target")
    def _stored_target(self, target: Target) -> Dict[str, Any]:
        # The form the platform stores in config.target, so a saved plan reads like the metric.
        return target.to_config()

    @model_validator(mode="before")
    @classmethod
    def _default_target(cls, data: Any) -> Any:
        if not isinstance(data, dict) or data.get("target") is not None:
            return data
        # A rule left without a target gets its class's default, as the server stores it.
        default = class_default_target(data.get("rule"))
        return {**data, "target": default} if default is not None else data


class MappingSpec(BaseModel):
    """Specification for a requirement-to-metric mapping."""

    requirement: str = Field(description="Requirement name")
    metrics: List[str] = Field(
        default_factory=list,
        description="Metric names that evaluate this requirement",
    )
    linked_metrics: List[str] = Field(
        default_factory=list,
        description="Metric names already linked to the requirement (internal progress tracker)",
    )
    completed: bool = Field(
        default=False,
        description="Whether this mapping has been created",
    )


class ArchitectPlan(BaseModel):
    """Complete test suite plan produced by the ArchitectAgent.

    Contains all specifications needed to create test sets,
    metrics, and requirement-metric mappings, optionally grouped
    under a project.
    """

    project: Optional[ProjectSpec] = Field(
        default=None,
        description="Project specification (omit if no project is needed)",
    )
    requirements: List[RequirementSpec] = Field(
        default_factory=list,
        description="Requirement specifications with reuse status",
    )
    test_sets: List[TestSetSpec] = Field(
        default_factory=list,
        description="Test set specifications",
    )
    metrics: List[MetricSpec] = Field(
        default_factory=list,
        description="Metric specifications",
    )
    requirement_metric_mappings: List[MappingSpec] = Field(
        default_factory=list,
        description="Requirement-to-metric mappings to create",
    )

    @field_validator("requirement_metric_mappings", mode="before")
    @classmethod
    def _coerce_mappings(cls, v: Any) -> Any:
        """Accept both legacy dict and new list-of-MappingSpec format."""
        if isinstance(v, dict):
            return [{"requirement": beh, "metrics": mnames} for beh, mnames in v.items()]
        return v

    @model_validator(mode="before")
    @classmethod
    def _mappings_from_metrics(cls, data: Any) -> Any:
        """A metric naming its requirement (``"requirement"`` or ``"requirements"``) is a
        mapping. Models write the link there, and dropping it failed the coverage check
        below on every retry."""
        if not isinstance(data, dict) or not isinstance(data.get("metrics"), list):
            return data
        mappings = list(cls._coerce_mappings(data.get("requirement_metric_mappings")) or [])
        known = {
            (str(m.get("requirement", "")).lower(), str(name).lower())
            for m in mappings
            if isinstance(m, dict)
            for name in m.get("metrics") or []
        }
        for metric in data["metrics"]:
            if not isinstance(metric, dict) or not metric.get("name"):
                continue
            named = metric.get("requirements", metric.get("requirement")) or []
            for requirement in [named] if isinstance(named, str) else named:
                key = (str(requirement).lower(), str(metric["name"]).lower())
                if key not in known:
                    known.add(key)
                    mappings.append({"requirement": requirement, "metrics": [metric["name"]]})
        return {**data, "requirement_metric_mappings": mappings}

    @model_validator(mode="after")
    def _validate_metric_coverage(self) -> "ArchitectPlan":
        """Ensure every test-set requirement has a linked metric that can judge its tests."""
        if not self.test_sets:
            return self

        requirement_to_metrics: Dict[str, List[str]] = {}
        for mapping in self.requirement_metric_mappings:
            key = mapping.requirement.lower()
            requirement_to_metrics.setdefault(key, []).extend(mapping.metrics)

        targets: Dict[str, TargetKind] = {
            metric.name.lower(): metric.target.on for metric in self.metrics
        }

        def judges(content: Content, metric_name: str) -> bool:
            # A metric judging the conversation is never run on a question.
            target = targets.get(metric_name.lower(), TargetKind.TURN)
            return content is Content.CONVERSATIONS or target is not TargetKind.CONVERSATION

        errors: List[str] = []
        for test_set in self.test_sets:
            if not test_set.requirements:
                continue
            for requirement in test_set.requirements:
                requirement_key = requirement.lower()
                linked_metrics = requirement_to_metrics.get(requirement_key, [])
                if not linked_metrics:
                    errors.append(
                        f"Test set '{test_set.name}' ({test_set.content.value}): "
                        f"requirement '{requirement}' has no requirement_metric_mappings entry; "
                        f'add {{"requirement": "{requirement}", "metrics": [...]}}, even '
                        "when the link already exists"
                    )
                    continue

                if not any(judges(test_set.content, name) for name in linked_metrics):
                    errors.append(
                        f"Test set '{test_set.name}' ({test_set.content.value}): "
                        f"requirement '{requirement}' is linked only to metrics that judge "
                        f"the conversation — linked: {', '.join(linked_metrics)}"
                    )

        if errors:
            bullet_list = "\n".join(f"- {err}" for err in errors)
            raise ValueError(
                "Metric coverage failed. Every requirement in a test set must have at "
                "least one linked metric that can judge its tests; a metric whose target "
                f'is "conversation" never runs on questions:\n{bullet_list}'
            )
        return self

    def to_markdown(self) -> str:
        """Render the plan as human-readable markdown with task list checkboxes."""
        lines: List[str] = []

        if self.project:
            lines.append(f"# {self.project.name}")
            lines.append("")
            lines.append(self.project.description)
            lines.append("")

        if self.requirements:
            lines.append("## Requirements")
            lines.append("")
            for b in self.requirements:
                box = "[x]" if b.completed else "[ ]"
                tag = f" *({b.reuse_status})*" if b.reuse_status != "new" else ""
                lines.append(f"- {box} **{b.name}**{tag}")
                if b.description:
                    lines.append(f"  {b.description}")
            lines.append("")

        if self.test_sets:
            lines.append("## Test Sets")
            lines.append("")
            for ts in self.test_sets:
                box = "[x]" if ts.completed else "[ ]"
                lines.append(f"- {box} **{ts.name}** — {ts.num_tests} tests ({ts.content.value})")
                if ts.requirements:
                    lines.append(f"  Requirements: {', '.join(ts.requirements)}")
                shortfall = ts.shortfall()
                if shortfall is not None:
                    lines.append(
                        f"  WROTE {ts.actual_tests} OF {ts.num_tests} — "
                        f"{shortfall} missing. Say so; do not report "
                        f"{ts.num_tests} tests."
                    )
            lines.append("")

        if self.metrics:
            lines.append("## Metrics")
            lines.append("")
            for m in self.metrics:
                box = "[x]" if m.completed else "[ ]"
                tag = f" *({m.reuse_status})*" if m.reuse_status != "new" else ""
                target = _target_words(m.target)
                if m.saved_target:
                    target += f" (saved target '{m.saved_target}')"
                lines.append(f"- {box} **{m.name}**{tag} — judges: {target}")
                if m.description:
                    lines.append(f"  {m.description}")
            lines.append("")

        if self.requirement_metric_mappings:
            lines.append("## Requirement-Metric Mappings")
            lines.append("")
            for mapping in self.requirement_metric_mappings:
                box = "[x]" if mapping.completed else "[ ]"
                lines.append(f"- {box} **{mapping.requirement}** → {', '.join(mapping.metrics)}")
            lines.append("")

        return "\n".join(lines)


def _target_words(target: Target) -> str:
    """A preset's label when it is used as is, else the target in words."""
    if target.is_bare:
        return preset_of(target.on).label
    return target.describe()


def build_save_plan_tool() -> Dict[str, Any]:
    """Build the ``save_plan`` tool definition from the Pydantic schema.

    Uses ``ArchitectPlan.model_json_schema()`` so the JSON schema
    stays in sync with the model automatically. Internal-only fields
    (like ``completed``) are stripped so the LLM never sees them.
    """
    schema = ArchitectPlan.model_json_schema()
    properties = dict(schema.get("properties", {}))
    defs = schema.get("$defs", {})

    _inline_refs(properties, defs)
    _strip_internal_fields(properties)

    if "project" in properties:
        properties["project"]["description"] = (
            "Project specification. Omit if no project is "
            "needed (e.g. ad-hoc tests for an existing endpoint)."
        )

    pydantic_required = schema.get("required", [])
    required = [k for k in pydantic_required if k != "project"]
    for key in ("requirements", "test_sets", "metrics"):
        if key not in required and key in properties:
            required.append(key)

    return {
        "name": InternalTool.SAVE_PLAN,
        "description": (
            "Save the structured test plan so it persists across "
            "turns. Call this ONCE during the planning phase, right "
            "before presenting the plan to the user. The saved plan "
            "will be injected into every subsequent prompt so you "
            "can follow it exactly during execution."
        ),
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": required,
        },
        ToolMeta.REQUIRES_CONFIRMATION: False,
        ToolMeta.READONLY_HINT: True,
    }


# ── schema helpers ────────────────────────────────────────────────


def _inline_refs(
    obj: Any,
    defs: Dict[str, Any],
) -> None:
    """Recursively replace ``$ref`` pointers with inline definitions."""
    if isinstance(obj, dict):
        if "$ref" in obj:
            ref_name = obj["$ref"].rsplit("/", 1)[-1]
            resolved = defs.get(ref_name, {})
            obj.clear()
            obj.update(resolved)
            _inline_refs(obj, defs)
        else:
            for v in obj.values():
                _inline_refs(v, defs)
    elif isinstance(obj, list):
        for item in obj:
            _inline_refs(item, defs)


def _strip_internal_fields(obj: Any) -> None:
    """Remove fields the LLM should not see (e.g. ``completed``)."""
    if isinstance(obj, dict):
        if "properties" in obj and isinstance(obj["properties"], dict):
            for key in list(obj["properties"]):
                if key in _INTERNAL_FIELDS:
                    del obj["properties"][key]
            if "required" in obj:
                obj["required"] = [r for r in obj["required"] if r not in _INTERNAL_FIELDS]
        for v in obj.values():
            _strip_internal_fields(v)
    elif isinstance(obj, list):
        for item in obj:
            _strip_internal_fields(item)
