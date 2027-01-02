import os
from enum import Enum, StrEnum

from rhesis.telemetry.attributes import AIAttributes

# Largest WebSocket message accepted, sized for base64-encoded file attachments. The
# server (uvicorn_worker.py, start.sh) refuses bigger frames before buffering them.
WS_MAX_MESSAGE_SIZE = 10 * 1024 * 1024
# Messages the server buffers per connection before the app reads them.
WS_MAX_QUEUE = 4


# Entity Types Enum - Unified for all entities including comments
class EntityType(Enum):
    GENERAL = "General"
    TEST = "Test"
    TEST_SET = "TestSet"
    TEST_RUN = "TestRun"
    TEST_RESULT = "TestResult"
    METRIC = "Metric"
    MODEL = "Model"
    PROMPT = "Prompt"
    REQUIREMENT = "Requirement"
    CATEGORY = "Category"
    TOPIC = "Topic"
    TASK = "Task"
    PROJECT = "Project"
    SOURCE = "Source"
    CHUNK = "Chunk"
    TRACE = "Trace"
    ARCHITECT_SESSION = "ArchitectSession"
    ANNOTATION = "Annotation"
    DEV_WORK = "DevWork"
    SAVED_TARGET = "SavedTarget"
    TAG = "Tag"

    @classmethod
    def get_value(cls, entity_type):
        """Get the string value of an entity type"""
        if isinstance(entity_type, cls):
            return entity_type.value
        return entity_type


#: Prefix on the synthetic user message that auto-resumes a session once the
#: background work it was waiting for has finished. Shared because three
#: places key off it: ``services/architect/waits.py`` builds the message, the
#: runner routes it to the auto-resume handler, and the notification catalog
#: uses it to tell a plan-concluding turn from an ordinary interactive one.
ARCHITECT_RESUME_PREFIX = "[TASK_COMPLETED]"


# TestType Enum - DB-level test classification aligned with initial_data.json type_lookup
class TestType(str, Enum):
    """
    Enum for test types.

    These are reserved test type values in the TypeLookup table:
    - SINGLE_TURN: Traditional single request-response tests
    - MULTI_TURN: Agentic multi-turn conversation tests using Penelope
    """

    SINGLE_TURN = "Single-Turn"
    MULTI_TURN = "Multi-Turn"

    @classmethod
    def get_value(cls, test_type):
        """Get the string value of a test type"""
        if isinstance(test_type, cls):
            return test_type.value
        return test_type

    @classmethod
    def from_string(cls, value: str):
        """Get enum from string value, accepting canonical or snake_case forms."""
        if not value:
            return None
        canonical = _TEST_TYPE_ALIASES.get(value, value)
        for test_type in cls:
            if test_type.value == canonical:
                return test_type
        return None


_TEST_TYPE_ALIASES = {
    "single_turn": "Single-Turn",
    "multi_turn": "Multi-Turn",
}


# TestSetType Enum - DB-level test set classification aligned with initial_data.json type_lookup
class TestSetType(str, Enum):
    SINGLE_TURN = "Single-Turn"
    MULTI_TURN = "Multi-Turn"

    @classmethod
    def get_value(cls, test_set_type):
        """Get the string value of a test set type"""
        if isinstance(test_set_type, cls):
            return test_set_type.value
        return test_set_type

    @classmethod
    def from_string(cls, value: str):
        """Get enum from string value, accepting canonical or snake_case forms."""
        if not value:
            return None
        canonical = _TEST_TYPE_ALIASES.get(value, value)
        for test_set_type in cls:
            if test_set_type.value == canonical:
                return test_set_type
        return None


# Metric TypeLookup values — aligned with initial_data.json and the frontend
class MetricBackendType:
    """Values for the BackendType type_lookup used on metrics."""

    CUSTOM = "custom"
    RHESIS = "rhesis"
    DEEPEVAL = "deepeval"
    GARAK = "garak"
    # A metric the application that defines it runs.
    SDK = "sdk"


class MetricType:
    """How a metric scores: values for the MetricType type_lookup, as in the SDK's MetricType.
    The server sets it (``metric_type_of``), whatever a caller sends."""

    JUDGE = "judge"
    # Checked against a field of the trace or an expectation, with no model.
    RULE = "rule"
    CODE = "code"
    FRAMEWORK = "framework"


# Marker requirement name stored in test_set.attributes["metadata"]["requirements"] for Explorer
# test sets. "Explorer" is the settled vocabulary (see explorer-roadmap.md 2.1) -- the value
# itself is legacy ("Adaptive Testing", the module's old name) and must not change: it is
# already persisted in existing test_set rows and matched via JSONB containment.
EXPLORER_REQUIREMENT_NAME = "Adaptive Testing"


# Requirement resource identifiers -- single source of truth for the router
# prefix/tags/resource-name and the JSON/dict key used by the test-generation
# streaming contract and the metric-seed JSON's "requirements" array.
REQUIREMENT_ROUTE_PREFIX = "/requirements"
REQUIREMENT_RESOURCE_NAME = "requirement"
REQUIREMENT_TAG = "requirements"
REQUIREMENT_LIST_KEY = "requirements"

REPORT_ROUTE_PREFIX = "/reports"
REPORT_RESOURCE_NAME = "report"
REPORT_TAG = "reports"

DEV_WORK_ROUTE_PREFIX = "/dev_work"
DEV_WORK_RESOURCE_NAME = "dev_work"
DEV_WORK_TAG = "dev_work"
#: ``db.info`` key naming the group a request's new rows are recorded under.
DEV_WORK_INFO_KEY = "_dev_work"


class DevWorkStatus(str, Enum):
    ACTIVE = "active"
    DISCARDED = "discarded"


class WorkItemRole(str, Enum):
    CREATED = "created"
    USED = "used"


class InstanceKind(str, Enum):
    CLOUD = "cloud"
    LOCAL = "local"


class CheckProblem(str, Enum):
    """Codes of the problems a readiness check reports, each with a message and a fix."""

    NO_MODEL = "no_model"
    NO_CONNECTION = "no_connection"
    FUNCTION_MISSING = "function_missing"
    NO_TRACES = "no_traces"
    TRACES_WITHOUT_FUNCTION = "traces_without_function"
    NOT_A_GIT_REPO = "not_a_git_repo"
    SDK_TOO_OLD = "sdk_too_old"


class CheckState(str, Enum):
    """`rhesis check`'s overall answer."""

    CONNECTED = "connected"
    PARTLY_CONNECTED = "partly_connected"
    NOT_CONNECTED = "not_connected"


class RunOrigin(str, Enum):
    """Where a run was started: by `rhesis run --dev` (local) or `rhesis run` (cli), or on the
    platform. The first two can be each other's baseline; a platform run is never one."""

    LOCAL = "local"
    CLI = "cli"
    PLATFORM = "platform"


class RunWarning(str, Enum):
    """Warnings a run summary carries, each with a count and a fix."""

    NO_CODE_VERSION = "no_code_version"
    CODE_CHANGED_DURING_RUN = "code_changed_during_run"
    RHESIS_USAGE_MISSING = "rhesis_usage_missing"
    PROBE_FAILED = "probe_failed"
    #: Only the @endpoint span arrived: the agent's model and tool calls are not traced.
    AGENT_STEPS_MISSING = "agent_steps_missing"


class DevRunError(str, Enum):
    """``detail.code`` of the errors `rhesis run` and `rhesis check` return."""

    FUNCTION_NOT_FOUND = "function_not_found"
    #: The checkout serves several functions and the call named none.
    FUNCTION_NEEDED = "function_needed"
    #: This branch has no test set of its own yet and the call named none.
    TEST_SET_NEEDED = "test_set_needed"
    TEST_SET_NOT_FOUND = "test_set_not_found"
    NO_TESTS = "no_tests"
    NOT_CONNECTED = "not_connected"
    RUN_NOT_FOUND = "run_not_found"
    INVALID_REQUEST = "invalid_request"
    PROBE_NOT_FOUND = "probe_not_found"
    RUN_NOT_FINISHED = "run_not_finished"
    NO_BASELINE = "no_baseline"
    BASELINE_NOT_COMPARABLE = "baseline_not_comparable"
    TRACE_NOT_FOUND = "trace_not_found"
    GROUP_NOT_FOUND = "group_not_found"


class ProbePhase(str, Enum):
    """When a probe read its state: before or after the test's calls."""

    BEFORE = "before"
    AFTER = "after"


class ComparisonVerdict(str, Enum):
    """What ``compare_runs`` concludes, overall and per metric."""

    BETTER = "better"
    WORSE = "worse"
    NOT_DISTINGUISHABLE = "not_distinguishable"
    TOO_FEW_TESTS = "too_few_tests"


class BaselineKind(str, Enum):
    """How a comparison's baseline is chosen. ``auto`` is this branch's previous run. It and
    ``default_branch`` are only asked for: what they find is stored as ``previous``."""

    AUTO = "auto"
    DEFAULT_BRANCH = "default_branch"
    PREVIOUS = "previous"
    EXPLICIT = "explicit"


class ComparisonMethod(str, Enum):
    """Stored with each comparison, so old results stay readable if the method changes."""

    SIGN_FLIP_V1 = "sign_flip_v1"
    JOINT_SIGN_FLIP_V2 = "joint_sign_flip_v2"


class FailureKind(str, Enum):
    """What a failure group is made of: failing metric results or tests that errored."""

    METRIC = "metric"
    EXECUTION_ERROR = "execution_error"


#: Most trials one run may ask for.
MAX_RUN_TRIALS = 10
#: What a request with the old name of ``trials`` is told.
REPEATS_RENAMED = "repeats is now trials; if you use the rhesis command, update rhesis-sdk"
#: Redis key prefix for the SDK version and code state a connection reported at register.
AGENT_STATE_KEY_PREFIX = "ws:agent:"
#: Redis key prefix for the code states the tests of one run reported.
RUN_CODE_KEY_PREFIX = "run_code:"


class DevWorkError(str, Enum):
    """``detail.code`` of the errors the dev work routes return."""

    AMBIGUOUS_PROJECT = "ambiguous_project"
    PROJECT_NOT_ACCESSIBLE = "project_not_accessible"
    WORK_ENDED = "work_ended"
    #: The call says nothing about which checkout and branch it is for.
    NO_WORK_CONTEXT = "no_work_context"


class FileTestSetError(str, Enum):
    """``detail.code`` of the errors about a test set kept in a file."""

    KEPT_IN_FILE = "kept_in_file"


# Error messages
ERROR_INVALID_UUID = "Invalid UUID format in input parameters: {error}"
ERROR_TEST_SET_NOT_FOUND = "Test set with ID {test_set_id} not found"
ERROR_ENTITY_NOT_FOUND = "{entity} with ID {entity_id} not found"
ERROR_BULK_CREATE_FAILED = "Failed to create {entity}: {error}"
ERROR_ASSOCIATION_FAILED = "An error occurred while creating test set associations: {error}"
ERROR_DISASSOCIATION_FAILED = "Failed to remove test set associations: {error}"

# Success messages
SUCCESS_ASSOCIATIONS_CREATED = "Successfully associated {count} new test{plural}"
SUCCESS_ASSOCIATIONS_REMOVED = "Successfully removed {count} test associations"

# Default values
DEFAULT_BATCH_SIZE = 100
DEFAULT_PRIORITY = 1

DEFAULT_CONVERSATION_DEBOUNCE_SECONDS = int(
    os.getenv("DEFAULT_CONVERSATION_DEBOUNCE_SECONDS", "300")
)  # Seconds of quiet before conversation metrics run, unless the project sets its own
#: The quiet period a project may set, in seconds. Its countdown must stay well inside the
#: broker's visibility timeout (2 h at least), or Redis redelivers the waiting task.
CONVERSATION_QUIET_SECONDS_RANGE = (60, 3_600)


class TestSetMetricSource(str, Enum):
    """Which metrics ``GET /test_sets/{id}/metrics`` lists."""

    TEST_SET = "test_set"
    REQUIREMENTS = "requirements"


class ProjectAttributeKey(str, Enum):
    """Keys of ``Project.attributes`` the backend reads."""

    TRACE_METRICS = "trace_metrics"
    CONVERSATION_QUIET_SECONDS = "conversation_quiet_seconds"
    TRACE_SAMPLING_RATE = "trace_sampling_rate"
    TRACE_RETENTION_DAYS = "trace_retention_days"
    EVALUATION_TIMEOUT = "evaluation_timeout"


# Legacy status-name vocabularies, kept only for the write-path bridges that
# still have to accept a free-text status name (app/outcomes.py's
# execution_verdict_from_status_name, and is_passed_status for a human
# review's own status). Nothing should classify a *stored* result with these
# -- read execution/verdict, which app/outcomes.py owns.
#
# All status names are lowercase for case-insensitive matching.
# There is deliberately no ERROR set: the one that existed lumped
# pending/review/cancelled in with error, disagreeing with Outcome, and its
# last consumer is gone.
TEST_RESULT_STATUS_PASSED = frozenset(
    ["pass", "passed", "completed", "complete", "success", "successful", "finished", "done"]
)
TEST_RESULT_STATUS_FAILED = frozenset(["fail", "failed"])


class ExecutionMode(str, Enum):
    """How a test run's tests are executed. Re-exported from jobs.enums."""

    SEQUENTIAL = "Sequential"
    PARALLEL = "Parallel"


class TestResultStatus(str, Enum):
    """Exact DB status names for test results (written to the status table).

    Display/review artefact only -- app/outcomes.py's Execution/Verdict
    columns are the source of truth for aggregation. INCONCLUSIVE is a
    fourth value because it names a real, distinct bucket
    (Outcome.INCONCLUSIVE) that this vocabulary never had a name for
    before: a metric legitimately reporting no pass/fail verdict used to
    collapse into FAIL by default rather than being shown as its own state.
    """

    PASS = "Pass"
    FAIL = "Fail"
    ERROR = "Error"
    INCONCLUSIVE = "Inconclusive"


# Status (entity type Trace) of a trace whose evaluation was skipped because the
# organization reached its model token limit. Not a TestResultStatus: it is no
# verdict, and must not appear among the statuses a reviewer can pick.
TRACE_SKIPPED_STATUS = "Skipped"


class AnnotationTarget(str, Enum):
    """What an annotation is about, within its parent entity.

    ``test_result``, ``trace`` and ``test`` are the entity-level targets (one per
    parent type); ``turn`` and ``metric`` address a part of the parent and carry a
    ``target_reference``. Using str mixin so values work directly in string
    comparisons and JSON.
    """

    TEST_RESULT = "test_result"
    TRACE = "trace"
    TEST = "test"
    TURN = "turn"
    METRIC = "metric"


# The entity-level target for each annotatable EntityType.
ENTITY_LEVEL_TARGETS: dict[str, str] = {
    EntityType.TEST_RESULT.value: AnnotationTarget.TEST_RESULT.value,
    EntityType.TRACE.value: AnnotationTarget.TRACE.value,
    EntityType.TEST.value: AnnotationTarget.TEST.value,
}


class OverallTestResult(str, Enum):
    """Aggregated result categories used in stats views and reporting.

    Multiple DB status names collapse into each bucket via the frozensets
    above and categorize_test_result_status(). A str enum so values work
    directly in SQL f-strings, ORM filters, and dict keys.
    """

    PASSED = "passed"
    FAILED = "failed"
    PENDING = "pending"
    ERROR = "error"


def categorize_test_result_status(status_name: str) -> str:
    """Categorize a test result status name into an OverallTestResult bucket.

    Args:
        status_name: The status name (case-insensitive)

    Returns:
        One of OverallTestResult.PASSED, .FAILED, or .ERROR
    """
    if not status_name:
        return OverallTestResult.ERROR

    status_lower = status_name.lower()

    if status_lower in TEST_RESULT_STATUS_PASSED:
        return OverallTestResult.PASSED
    elif status_lower in TEST_RESULT_STATUS_FAILED:
        return OverallTestResult.FAILED
    else:
        return OverallTestResult.ERROR


# AISpanAttributes.SPAN_SOURCE of a span built from what a response reported.
REPORTED_SPAN_SOURCE = "reported"
# AISpanAttributes.SPAN_SOURCE of a span the backend made from probe reads.
PROBE_SPAN_SOURCE = "probe"
# Attributes on a trace's root span: the endpoint's id (written by the invoker and by the
# SDK's @endpoint), and each value the response mapping reported (``rhesis.reported.<name>``).
ENDPOINT_ID_SPAN_ATTRIBUTE = AIAttributes.ENDPOINT_ID
REPORTED_ATTRIBUTE_PREFIX = "rhesis.reported."


class MappedField(StrEnum):
    """Response mapping fields that put something in an endpoint's trace. Mirrored in the
    SDK's ``entities/endpoint_report.py``."""

    OUTPUT = "output"
    TOOL_CALLS = "tool_calls"
    CONTEXT = "context"
    METADATA = "metadata"
    USAGE = "usage"
    CONVERSATION_ID = "conversation_id"


class TargetAvailability(StrEnum):
    """Whether an endpoint can give a metric target something to judge."""

    SEEN = "seen"
    NOT_SEEN = "not_seen"
    """Possible, but nothing of the kind was seen recently."""
    NOT_POSSIBLE = "not_possible"
    """The endpoint's settings rule it out."""


class ConversationSummaryKey(StrEnum):
    """Keys of a multi-turn test result's ``test_output.conversation_summary``: the list, and
    each turn's message and answer (Penelope's ``ConversationTurn``)."""

    SUMMARY = "conversation_summary"
    MESSAGE = "penelope_message"
    RESPONSE = "target_response"


class EndpointTraceTier(StrEnum):
    """How much an endpoint's recent traces hold; the highest one present."""

    NONE = "none"
    """No trace in the window."""
    INVOCATION = "invocation"
    """Only the span the invoker writes."""
    REPORTED = "reported"
    """Plus spans or attributes from the response mapping."""
    TRACED = "traced"
    """Plus the endpoint's own spans."""
    UNKNOWN = "unknown"
    """The report was cut short before it could tell."""


# OpenTelemetry Semantic Convention attribute keys for AI/LLM spans.
# See: https://opentelemetry.io/docs/specs/semconv/gen-ai/
class AISpanAttributes:
    """Attribute keys stored in Trace.attributes (JSONB)."""

    OPERATION_TYPE = "ai.operation.type"
    MODEL_NAME = "ai.model.name"
    MODEL_PROVIDER = "ai.model.provider"
    AGENT_NAME = "ai.agent.name"
    TOOL_NAME = "ai.tool.name"
    # "reported" on a span built from what a response reported, which has no timing.
    SPAN_SOURCE = "rhesis.span.source"
    # The trace id a conversation turn arrived under over OTLP, before it was
    # joined onto its conversation's trace.
    SOURCE_TRACE_ID = "rhesis.otlp.source_trace_id"
    TOKENS_INPUT = "ai.llm.tokens.input"
    TOKENS_OUTPUT = "ai.llm.tokens.output"
    TOKENS_TOTAL = "ai.llm.tokens.total"
    # Cached prompt tokens, billed at their own rates rather than the input rate.
    TOKENS_CACHE_WRITE = "ai.llm.tokens.cache_write"
    TOKENS_CACHE_READ = "ai.llm.tokens.cache_read"

    # Only spans with this operation type carry countable token usage. Agent-run
    # spans repeat their children's tokens as an aggregate, so counting them too
    # double-counts the trace.
    #
    # This also excludes embedding spans, which carry ai.llm.tokens.* but map to
    # embedding.create. That is deliberate: enrichment never priced embeddings, so
    # counting their tokens would put tokens and cost back out of step.
    OPERATION_LLM_INVOKE = "llm.invoke"


class SpanType:
    """Values of Trace.span_type. The rule is in services/telemetry/span_types.py.

    Any other ai.operation.type (tool.invoke, agent.invoke, ...) passes through as-is.
    """

    LLM_INVOKE = AISpanAttributes.OPERATION_LLM_INVOKE
    SPAN = "span"
    MAX_LENGTH = 64


class MetricResultSource(str, Enum):
    """Where a stored metric result came from: a test run, or production traces."""

    TEST = "test"
    TRACE = "trace"


class MetricResultLevel(str, Enum):
    """A stored metric result is a metric's combined verdict, or one unit it judged."""

    METRIC = "metric"
    UNIT = "unit"


class ResultVerdict(str, Enum):
    """A stored result's verdict, and a span's worst one for the trace view's badges."""

    PASS = "pass"
    FAIL = "fail"
    NOT_APPLICABLE = "not_applicable"
    INCONCLUSIVE = "inconclusive"


#: Worse verdicts rank higher; a span's badge shows its worst.
RESULT_VERDICT_RANK = {
    ResultVerdict.NOT_APPLICABLE: 0,
    ResultVerdict.PASS: 1,
    ResultVerdict.INCONCLUSIVE: 2,
    ResultVerdict.FAIL: 3,
}


class MetricEntryKey(str, Enum):
    """Keys of one stored metric entry (in ``test_metrics`` or ``trace_metrics``) and of each
    judged unit's row in its ``spans``. The SDK writes them as ``ResultKey``; stored JSON from
    any SDK version is read by these names, so the backend keeps its own list."""

    IS_SUCCESSFUL = "is_successful"
    NOT_APPLICABLE = "not_applicable"
    ERROR = "error"
    """Why the metric could not judge; its score and verdict are then placeholders."""
    REASON = "reason"
    TARGET = "target"
    SPANS = "spans"
    SPAN_ID = "span_id"
    TRACE_ID = "trace_id"
    NAME = "name"
    KIND = "kind"
    AGENT = "agent"
    TURN = "turn"
    SCORE = "score"
    MEASURED = "measured"
    EXPECTED = "expected"
    METRIC_ID = "metric_id"
    """The id of the metric that produced the entry, stamped by the evaluator."""
    RELEVANT_SPANS = "relevant_spans"
    """The spans a judge reading the trace cited, each ``{index, span_id, kind, name}``."""


class MetricConfigKey(str, Enum):
    """Keys of ``metric.config`` an update keeps when it leaves them out: what the metric
    judges, and what a judge reads. Mirrors the SDK's target and ``BaseJudgeConfig``."""

    TARGET = "target"
    JUDGE_INPUT = "judge_input"
    TRACE_TEXT_MAX_CHARS = "trace_text_max_chars"
    TARGET_NOTE = "target_note"
    """The description a target was read from, kept as a note: never part of the target."""
    CODE_REVIEW = "code_review"
    """The review of a code metric's code. Only the server writes it."""


#: Keys of ``metric.config`` that are no setting of the metric's class.
NOT_SETTINGS = (
    MetricConfigKey.TARGET.value,
    MetricConfigKey.TARGET_NOTE.value,
    MetricConfigKey.CODE_REVIEW.value,
)


#: The SDK class of a metric that is Python code, and where its config keeps the code.
CODE_METRIC_CLASS = "CodeMetric"
CODE_METRIC_CODE = "code"


class CodeVerdict(str, Enum):
    """What the review of a metric's code found."""

    OK = "ok"
    SUSPICIOUS = "suspicious"
    MALICIOUS = "malicious"
    NOT_REVIEWED = "not_reviewed"


class RunMetricKey(str, Enum):
    """Keys of a run's chosen metrics (``test_configuration.attributes["metrics"]``)."""

    ID = "id"
    NAME = "name"
    TARGET = "target"
    """What the metric judges in this run only, in place of its saved target."""


class JobType(StrEnum):
    """``job.job_type`` of the jobs that code looks up by type."""

    TRACE_RESCORE = "telemetry.rescore.rescore_traces"


#: The class of a judge, also of one created without a class.
JUDGE_CLASS = "Judge"
GOAL_ACHIEVEMENT_CLASS = "GoalAchievementJudge"
#: What ``Judge`` was before, by score type, and the class it replaced for conversations.
RETIRED_JUDGE_CLASSES = {"numeric": "NumericJudge", "categorical": "CategoricalJudge"}
RETIRED_METRIC_CLASSES = frozenset({*RETIRED_JUDGE_CLASSES.values(), "ConversationalJudge"})


class TraceMetricsSection(str, Enum):
    """Top-level keys of ``trace.trace_metrics``. Turn results sit on the turn's root span,
    conversation results on the trace's first root span only."""

    TURN = "turn_metrics"
    CONVERSATION = "conversation_metrics"


#: Stored metric reasons are cut to this many characters.
METRIC_RESULT_REASON_LIMIT = 4000


# Keys inside Trace.enriched_data (JSONB) populated by the enrichment service.
class EnrichedDataKeys:
    """Top-level and nested keys in Trace.enriched_data."""

    COSTS = "costs"
    TOTAL_COST_USD = "total_cost_usd"
    TOTAL_COST_EUR = "total_cost_eur"
    TOTAL_TOKENS = "total_tokens"
    TOTAL_INPUT_TOKENS = "total_input_tokens"
    TOTAL_OUTPUT_TOKENS = "total_output_tokens"
    TOTAL_INPUT_COST_USD = "total_input_cost_usd"
    TOTAL_OUTPUT_COST_USD = "total_output_cost_usd"
    BREAKDOWN = "breakdown"
    SPAN_ID = "span_id"
    MODEL_NAME = "model_name"
    PROVIDER = "provider"
    INPUT_COST_USD = "input_cost_usd"
    OUTPUT_COST_USD = "output_cost_usd"
    INPUT_TOKENS = "input_tokens"
    OUTPUT_TOKENS = "output_tokens"
    MODELS_USED = "models_used"
    PROVIDERS_USED = "providers_used"


# Test Execution Context Constants
class TestExecutionContext:
    """Constants for test execution context injection."""

    # Key for context in function kwargs dict
    CONTEXT_KEY = "_rhesis_test_context"

    # Field names in context dict
    class Fields:
        TEST_RUN_ID = "test_run_id"
        TEST_ID = "test_id"
        TEST_RESULT_ID = "test_result_id"
        TEST_CONFIGURATION_ID = "test_configuration_id"
        TRIAL_INDEX = "trial_index"
        # The name SDK 0.24.0 reads; sent beside TRIAL_INDEX.
        TRIAL_INDEX_0_24 = "repeat_index"

    # Span attribute names (OpenTelemetry semantic conventions)
    class SpanAttributes:
        TEST_RUN_ID = "rhesis.test.run_id"
        TEST_ID = "rhesis.test.id"
        TEST_RESULT_ID = "rhesis.test.result_id"
        TEST_CONFIGURATION_ID = "rhesis.test.configuration_id"
        TRIAL_INDEX = "rhesis.test.trial"
        # The name SDK 0.24.0 writes.
        TRIAL_INDEX_0_24 = "rhesis.test.repeat"


# A root span with one of these is a turn of a platform endpoint or of a test run.
PLATFORM_TURN_ATTRIBUTES = (
    ENDPOINT_ID_SPAN_ATTRIBUTE,
    TestExecutionContext.SpanAttributes.TEST_RUN_ID,
)
