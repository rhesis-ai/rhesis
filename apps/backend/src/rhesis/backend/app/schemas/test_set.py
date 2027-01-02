from collections import Counter
from datetime import datetime
from enum import Enum
from typing import Annotated, Any, ClassVar, Dict, List, Optional, Union

from pydantic import (
    UUID4,
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    field_validator,
    model_validator,
)

from rhesis.backend.app.auth.capabilities import Permission, ResourceType
from rhesis.backend.app.constants import (
    MAX_RUN_TRIALS,
    REPEATS_RENAMED,
    ExecutionMode,
    TestSetType,
    TestType,
)
from rhesis.backend.app.schemas.base import Base, BulkIds, ServerIdentity
from rhesis.backend.app.schemas.kept_in_file import WithFileAffordances
from rhesis.backend.app.schemas.metric import MetricCreate
from rhesis.backend.app.schemas.references import StatusReference, TypeLookupReference
from rhesis.backend.app.schemas.tag import Tag, TagRead
from rhesis.backend.app.schemas.user import UserReference


class TagMatch(str, Enum):
    """Whether a test needs any of the chosen tags, or every one of them."""

    ANY = "any"
    ALL = "all"


class MetricsSource(str, Enum):
    """Enum for tracking the source of metrics used in a test execution."""

    REQUIREMENT = "requirement"
    TEST_SET = "test_set"
    # A file can give single requirements metrics besides the test set's.
    TEST_SET_AND_REQUIREMENT = "test_set_and_requirement"
    EXECUTION_TIME = "execution_time"


# TestSet schemas
class TestSetBase(Base):
    name: str
    description: Optional[str] = None
    short_description: Optional[str] = None
    slug: Optional[str] = None
    status_id: Optional[UUID4] = None
    tags: Optional[List[Tag]] = []
    test_set_type_id: Optional[UUID4] = None
    attributes: Optional[dict] = None
    user_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None
    priority: Optional[int] = 0
    organization_id: Optional[UUID4] = None


class TestSetCreate(TestSetBase):
    test_set_type_id: UUID4


class ExplorerTestSetCreate(Base):
    """Request body for creating a test set for Explorer (test tree)."""

    name: str
    description: Optional[str] = None


class TestSetUpdate(TestSetBase):
    name: str = None


class TestSet(TestSetBase, ServerIdentity):
    id: UUID4
    created_at: Union[datetime, str]
    updated_at: Union[datetime, str]
    # Response-only (not on TestSetBase) -- a client-settable flag would let anyone
    # forge an Explorer set.
    explorer_row: bool = False
    # Response-only for the same reason: a client-settable metric_id would let
    # anyone hide a test set from the list, or unhide a metric's tuning set.
    metric_id: Optional[UUID4] = None

    model_config = ConfigDict(from_attributes=True)


# The detailed model with expanded relations. status is kept despite the exclusions
# below: it's referenced today only as an OData filter path ('status.name'), so its
# consumption is unclear rather than confirmed-unused.
class TestSetDetail(TestSet, WithFileAffordances):
    __resource_type__: ClassVar[Optional[str]] = ResourceType.TEST_SET
    __file_actions__: ClassVar[tuple[str, ...]] = (Permission.TestSet.UPDATE,)

    name: Optional[str] = None
    tags: Optional[List[TagRead]] = None
    attributes: Optional[Dict[str, Any]] = None
    counts: Optional[Dict[str, Any]] = None

    status: Optional[StatusReference] = None
    test_set_type: Optional[TypeLookupReference] = None
    user: Optional[UserReference] = None


# Bulk creation models
#: Category and topic of a test that names none.
DEFAULT_GROUPING = "General"


class TestPrompt(BaseModel):
    content: str
    language_code: str = "en"
    expected_response: Optional[str] = None


class TestData(BaseModel):
    """One test, as creating a set and adding to one both take it."""

    # Optional for Multi-Turn tests. A plain string is the prompt's content (see the
    # validator); naming str here puts that form in the OpenAPI and MCP schemas.
    prompt: Optional[Union[TestPrompt, str]] = None
    # A test needs no requirement when its set names its judges (TestSetBulkCreate.metrics).
    requirement: Optional[str] = None
    category: str = DEFAULT_GROUPING
    topic: str = DEFAULT_GROUPING
    # Typed as the enum so the two legal values appear in the OpenAPI schema.
    # The before-validator keeps accepting loose casing from existing clients.
    test_type: Optional[TestType] = None
    test_configuration: Optional[Dict[str, Any]] = None
    test_parameters: Optional[Dict[str, Any]] = None
    assignee_id: Optional[UUID4] = None
    owner_id: Optional[UUID4] = None
    status: Optional[str] = None
    priority: Optional[int] = None
    metadata: Optional[Dict[str, Any]] = {}

    @model_validator(mode="before")
    @classmethod
    def as_agents_write_it(cls, data: Any) -> Any:
        from rhesis.backend.app.schemas.validators import normalise_bulk_test

        return normalise_bulk_test(data)

    @field_validator("test_type", mode="before")
    @classmethod
    def validate_test_type(cls, v: Optional[str]) -> Optional[str]:
        from rhesis.backend.app.schemas.validators import format_test_type

        return format_test_type(v)

    @field_validator("assignee_id", "owner_id")
    @classmethod
    def validate_uuid(cls, v):
        if v is None or v == "" or (isinstance(v, str) and v.strip() == ""):
            return None
        # Additional validation for UUID format
        try:
            from uuid import UUID

            if isinstance(v, str):
                UUID(v)  # This will raise ValueError if invalid
            return v
        except (ValueError, TypeError):
            # If it's not a valid UUID, return None instead of raising an error
            return None

    @field_validator("test_configuration")
    @classmethod
    def validate_multi_turn_or_prompt(cls, v, info):
        """
        Validate that either:
        - prompt is provided (single-turn test), OR
        - test_configuration with goal is provided (multi-turn test)
        """

        prompt = info.data.get("prompt")

        if prompt:
            from rhesis.backend.app.schemas.validators import validate_test_config_content

            return validate_test_config_content(v)

        # If no prompt, must be multi-turn - validate goal exists
        if not v or not v.get("goal"):
            raise ValueError(
                "Either 'prompt' must be provided (for single-turn tests) "
                "or 'test_configuration' with 'goal' must be provided (for multi-turn tests)"
            )

        from rhesis.backend.app.schemas.validators import validate_test_config_content

        return validate_test_config_content(v)

    @model_validator(mode="after")
    def has_something_to_send(self) -> "TestData":
        """The check above runs only when a test_configuration was sent."""
        if not self.test_configuration and not (self.prompt and self.prompt.content.strip()):
            raise ValueError("give it a prompt, or a test_configuration with a goal")
        return self


class TestSetBulkCreate(BaseModel):
    name: str
    description: Optional[str] = None
    short_description: Optional[str] = None
    # Typed as the enum so the two legal values appear in the OpenAPI schema.
    # The before-validator keeps accepting loose casing from existing clients.
    test_set_type: TestSetType
    owner_id: Optional[UUID4] = None
    assignee_id: Optional[UUID4] = None
    priority: Optional[int] = None
    project_id: Optional[UUID4] = None
    tests: List[TestData]
    metadata: Optional[Dict[str, Any]] = None
    metrics: List[str] = Field(
        default_factory=list,
        description="Judges for every test in the set, by name or id. "
        "'Matches the expected answer' is built in: it compares each reply with the test's "
        "expected_response.",
    )

    @field_validator("test_set_type", mode="before")
    @classmethod
    def validate_test_set_type(cls, v: str) -> str:
        from rhesis.backend.app.schemas.validators import format_test_set_type

        return format_test_set_type(v)

    @field_validator("owner_id", "assignee_id")
    @classmethod
    def validate_uuid_fields(cls, v):
        if v is None or v == "" or (isinstance(v, str) and v.strip() == ""):
            return None
        # Additional validation for UUID format
        try:
            from uuid import UUID

            if isinstance(v, str):
                UUID(v)  # This will raise ValueError if invalid
            return v
        except (ValueError, TypeError):
            # If it's not a valid UUID, return None instead of raising an error
            return None

    @model_validator(mode="after")
    def validate_tests_match_set_type(self):
        """Reject mixed or mismatched turn types instead of persisting them.

        Preflight reads the set type while execution reads each test type; a
        mismatch makes preflight validate the wrong execution mode.
        """
        from rhesis.backend.app.schemas.validators import resolve_test_type

        declared_type = TestSetType.get_value(self.test_set_type)
        mismatches = []
        for index, test in enumerate(self.tests):
            effective_type = resolve_test_type(
                test.model_dump(exclude_none=True),
                test_set_type=declared_type,
                default_test_type=declared_type,
            )
            if effective_type != declared_type:
                mismatches.append((index, effective_type))

        if not mismatches:
            return self

        if len({effective for _, effective in mismatches}) > 1 or len(mismatches) < len(self.tests):
            raise ValueError(
                f"Test set type is '{declared_type}' but tests resolve to mixed turn types; "
                "split the payload into separate Single-Turn and Multi-Turn test sets."
            )

        index, effective_type = mismatches[0]
        fix = (
            "set test_type on the test, or send test_configuration with a goal instead of prompt"
            if declared_type == TestSetType.MULTI_TURN.value
            else "set test_type on the test, or send a prompt instead of test_configuration.goal"
        )
        raise ValueError(
            f"test[{index}] resolves to '{effective_type}', which does not match test set "
            f"type '{declared_type}'; {fix}."
        )


FileKey = Annotated[str, Field(max_length=100, pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")]


class SyncedTest(TestData):
    """A test kept in a file. Its key names it for good; its content decides its version."""

    key: FileKey

    # The turn limits the file gives, before the platform's default fills one in.
    _own_limits: frozenset = PrivateAttr(default=frozenset())

    @model_validator(mode="wrap")
    @classmethod
    def note_the_limits(cls, data: Any, handler: ModelWrapValidatorHandler) -> "SyncedTest":
        test = handler(data)
        sent = (data.get("test_configuration") if isinstance(data, dict) else None) or {}
        test._own_limits = frozenset(n for n in sent if sent[n] is not None and "turns" in n)
        return test

    def sets_limit(self, name: str) -> bool:
        return name in self._own_limits


Holdout = Annotated[
    float,
    Field(
        gt=0,
        lt=1,
        description="The share of the tests, picked by their keys, whose results a coding agent "
        "sees only as a total.",
    ),
]


class FileSource(BaseModel):
    """Where a synced file is: its repository, its path there, and the checkout's branch."""

    remote_url: Optional[str] = Field(
        default=None, max_length=2048, description="The repository's remote, if it has one"
    )
    path: Optional[str] = Field(default=None, max_length=1024)
    branch: Optional[str] = Field(default=None, max_length=200)
    commit: Optional[str] = Field(default=None, max_length=64)
    on_default_branch: bool = False


class PulledTestSet(BaseModel):
    """A test set made on the platform that this file is a copy of. It keeps its rows, and so
    its history."""

    test_set_id: UUID4
    tests: Dict[str, UUID4] = Field(description="The id of each test, by its key in the file.")


class SyncedRequirement(BaseModel):
    """A requirement a file defines: what it says, and the metrics that judge its tests."""

    # As the UI saves them. A YAML block ends in a line break.
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=1)
    description: Optional[str] = None
    metrics: List[Union[str, MetricCreate]] = Field(
        default_factory=list,
        description="Saved metrics by name or id, and metrics defined here or elsewhere in the "
        "file. They judge this requirement's tests besides the test set's metrics.",
    )


class TestSetSync(TestSetBulkCreate):
    """A test set kept as a file, whole: a test it no longer lists leaves the test set."""

    key: FileKey = Field(description="The file's name without its extension")
    source: FileSource = Field(default_factory=FileSource)
    tests: List[SyncedTest] = Field(min_length=1)
    metrics: List[Union[str, MetricCreate]] = Field(
        default_factory=list,
        description="Saved metrics by name or id, and metrics defined in the file.",
    )
    requirements: List[SyncedRequirement] = Field(default_factory=list)
    holdout: Optional[Holdout] = None
    pulled_from: Optional[PulledTestSet] = None

    @field_validator("tests")
    @classmethod
    def keys_are_unique(cls, tests: List[SyncedTest]) -> List[SyncedTest]:
        counts = Counter(test.key for test in tests)
        if repeated := sorted(key for key, count in counts.items() if count > 1):
            raise ValueError(f"two tests have the key {', '.join(repeated)}")
        return tests

    @field_validator("requirements")
    @classmethod
    def names_are_unique(cls, requirements: List[SyncedRequirement]) -> List[SyncedRequirement]:
        counts = Counter(requirement.name.strip().lower() for requirement in requirements)
        if repeated := sorted(name for name, count in counts.items() if count > 1):
            raise ValueError(f"two requirements are named {', '.join(repeated)}")
        return requirements


class SyncedTestVersion(BaseModel):
    key: str
    id: UUID4
    created: bool


class SyncedMetricVersion(BaseModel):
    name: str
    id: UUID4
    created: bool


class SyncedRequirementVersion(BaseModel):
    name: str
    id: UUID4
    metrics: List[SyncedMetricVersion]


class OtherFile(BaseModel):
    name: str
    path: str


class TestSetSyncResponse(BaseModel):
    """The rows that hold this version of the file. A run takes them by id: the test set
    itself may show another branch's."""

    id: UUID4
    key: str
    name: str
    created: bool
    # Whether the test set shows what the file says, and whose branch's it shows.
    shown: bool
    shown_branch: Optional[str] = None
    tests: List[SyncedTestVersion]
    metrics: List[SyncedMetricVersion]
    requirements: List[SyncedRequirementVersion] = Field(default_factory=list)
    holdout: Optional[float] = None
    # The repository's other test sets kept in files, for a sync from the default branch.
    other_files: List[OtherFile] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)


class TestSetBulkResponse(BaseModel):
    id: UUID4
    name: str
    description: Optional[str] = None
    short_description: Optional[str] = None
    status_id: Optional[UUID4] = None
    user_id: Optional[UUID4] = None
    organization_id: Optional[UUID4] = None
    attributes: Optional[Dict[str, Any]] = None
    # How many tests the set actually ended up with, which is not always how
    # many were sent. The MCP count_check on create_test_set_bulk reads this
    # field by name, so an agent reporting the request instead of the result
    # is contradicted by the response (issue #2516). Set by the router.
    total_tests: int = 0

    model_config = ConfigDict(from_attributes=True)


class TestSetBulkAssociateRequest(BaseModel):
    test_ids: BulkIds


class TestSetTestTag(BaseModel):
    """A tag used on a test set's tests, and how many of them carry it."""

    name: str
    test_count: int


class TestSetBulkAssociateResponse(BaseModel):
    success: bool
    total_tests: int
    message: str
    metadata: Dict[str, Any] = {
        "new_associations": None,
        "existing_associations": None,
        "invalid_associations": None,
        "existing_test_ids": None,
        "invalid_test_ids": None,
    }

    model_config = ConfigDict(from_attributes=True)


class TestSetBulkDisassociateRequest(BaseModel):
    test_ids: BulkIds


class TestSetBulkDisassociateResponse(BaseModel):
    success: bool
    total_tests: int
    removed_associations: int
    message: str


class TestSetBulkDeleteRequest(BaseModel):
    test_set_ids: BulkIds


class TestSetBulkDeleteResponse(BaseModel):
    deleted_ids: List[str]
    not_found_ids: List[str]


class ExecutionMetric(BaseModel):
    """Metric specification for execution-time metric override.

    When specified at execution time, these metrics completely override
    test set metrics and requirement metrics.
    """

    id: UUID4
    name: str
    target: Optional[Union[str, Dict[str, Any]]] = Field(
        default=None,
        description=(
            "What the metric judges in this run only, in place of its saved target: a "
            'preset such as "retrieval", or a target object.'
        ),
    )


#: How many tags a run can filter its tests by.
MAX_TESTS_TAGGED = 20


class TestSetExecutionRequest(BaseModel):
    """Request model for test set execution with flexible execution options."""

    # `validate_default` so an omitted field is filled in too. Without it the
    # validator below only ran when a caller sent the key, and a request that
    # left it out recorded no mode at all. The run still went parallel, and the
    # Configuration tab, with nothing to read, said "Default" instead of naming
    # the mode it ran in.
    execution_options: Optional[Dict[str, Any]] = Field(default=None, validate_default=True)
    metrics: Optional[List[ExecutionMetric]] = None
    reference_test_run_id: Optional[UUID4] = None
    execution_model_id: Optional[UUID4] = None
    evaluation_model_id: Optional[UUID4] = None
    experiment_id: Optional[UUID4] = Field(
        default=None,
        description=(
            "When set (optionally with version / environment), intent is stored on the "
            "created test configuration and resolved into a run snapshot at queue "
            "time. Omit experiment_id, version, and environment for legacy executions."
        ),
    )
    version: Optional[str] = None
    environment: Optional[str] = None
    tests_tagged_match: TagMatch = Field(
        TagMatch.ANY,
        description=(
            "Whether a test needs any of tests_tagged or all of them. Ignored when "
            "tests_tagged is empty."
        ),
    )
    tests_tagged: List[str] = Field(
        default_factory=list,
        max_length=MAX_TESTS_TAGGED,
        description="Run only the tests carrying any of these tags. Empty runs every test.",
    )

    @field_validator("tests_tagged")
    @classmethod
    def clean_tests_tagged(cls, v: List[str]) -> List[str]:
        return list(dict.fromkeys(tag.strip() for tag in v if tag.strip()))

    @field_validator("execution_options")
    @classmethod
    def validate_execution_options(cls, v):
        default = ExecutionMode.PARALLEL.value
        if v is None:
            return {"execution_mode": default}
        if "repeats" in v:
            raise ValueError(REPEATS_RENAMED)
        trials = v.get("trials", 1)
        if type(trials) is not int or not 1 <= trials <= MAX_RUN_TRIALS:
            raise ValueError(f"trials must be a whole number from 1 to {MAX_RUN_TRIALS}")
        if v.get("execution_mode") is None:
            # Named, not left out, so what ran is on the record and readers do not
            # have to know which mode the worker falls back to.
            v["execution_mode"] = default
            return v
        try:
            v["execution_mode"] = ExecutionMode(v["execution_mode"]).value
        except ValueError:
            allowed = ", ".join(f'"{mode.value}"' for mode in ExecutionMode)
            raise ValueError(f"execution_mode must be one of {allowed}") from None
        return v

    @model_validator(mode="after")
    def refuse_trials_on_stored_outputs(self):
        if self.reference_test_run_id and self.execution_options.get("trials", 1) > 1:
            raise ValueError("trials can't be combined with reference_test_run_id")
        return self


class RunVersions(BaseModel):
    """The versions of a file's tests and metrics to run, by the ids its sync returned."""

    tests: List[UUID4] = Field(min_length=1, max_length=10_000)
    metrics: List[UUID4] = Field(
        default_factory=list,
        description="Those that judge every test. A test that neither these nor `requirements` "
        "judge is judged by its requirement's metrics on the platform.",
    )
    requirements: Optional[Dict[UUID4, List[UUID4]]] = Field(
        default=None,
        max_length=10_000,
        description="The metrics the file gives each requirement, for that requirement's tests.",
    )
    holdout: Optional[Holdout] = None


class ExecuteTestSetRequest(TestSetExecutionRequest):
    """A run of one test set. A batch or a schedule runs what each test set shows, so only
    this takes versions."""

    versions: Optional[RunVersions] = Field(
        default=None,
        description=(
            "Only for a test set kept as a file: run these versions, as POST /test_sets/sync "
            "returned them, whatever the test set shows. Omit to run what it shows."
        ),
    )


class TestRunRescoreRequest(BaseModel):
    """Request to re-score a test run with different metrics.

    No endpoints will be invoked -- only metric evaluation on stored outputs.
    """

    metrics: Optional[List[ExecutionMetric]] = None
    execution_options: Optional[Dict[str, Any]] = None
    evaluation_model_id: Optional[UUID4] = None
