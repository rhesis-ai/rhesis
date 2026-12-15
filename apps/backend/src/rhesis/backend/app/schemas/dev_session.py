"""Dev session requests and responses. Responses are sized for an agent's context: the
page has the long material."""

from datetime import datetime
from typing import ClassVar, Dict, List, Optional

from pydantic import UUID4, BaseModel, ConfigDict, Field

from rhesis.backend.app.auth.capabilities import ResourceType
from rhesis.backend.app.constants import ApprovalMode, DevSessionStatus, SessionEventKind
from rhesis.backend.app.schemas.affordances import WithPermittedActions

_MAX_BUDGET_USD = 100_000
_MAX_IDS = 100
_MAX_FILES = 200

Budget = Optional[float]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Requests ----------------------------------------------------------------------------


class RepoIn(_Strict):
    name: str = Field(min_length=1, max_length=200, description="The repository's folder name")
    remote_url: Optional[str] = Field(
        default=None,
        max_length=2048,
        description="`git remote get-url origin`, without credentials",
    )
    checkout_id: Optional[str] = Field(
        default=None,
        pattern=r"^[a-z0-9]{6,16}$",
        description=(
            "This checkout's id from .rhesis/settings.local.json. Its agent registers under "
            "local-<checkout_id>, and the session's runs and checks go there."
        ),
    )


class DevSessionStart(_Strict):
    request: str = Field(min_length=1, max_length=20_000, description="The developer's words")
    repo: RepoIn
    title: Optional[str] = Field(default=None, max_length=200)
    project_id: Optional[UUID4] = Field(default=None, description="Skip matching the repo")
    budget_usd: Budget = Field(default=None, ge=0, le=_MAX_BUDGET_USD)


class PlanFlow(_Strict):
    name: str = Field(max_length=200)
    risk: str = Field(max_length=16)
    why: Optional[str] = Field(default=None, max_length=500)


class PlanProbe(_Strict):
    name: str = Field(max_length=128)
    reads: Optional[str] = Field(default=None, max_length=500)


class FirstCheck(_Strict):
    conversations: int = Field(ge=0, le=10_000)
    estimate_usd: Optional[float] = Field(default=None, ge=0)


class SessionPlan(_Strict):
    summary: str = Field(max_length=2_000)
    flows: List[PlanFlow] = Field(default_factory=list, max_length=20)
    requirement_ids: List[UUID4] = Field(default_factory=list, max_length=_MAX_IDS)
    metric_ids: List[UUID4] = Field(default_factory=list, max_length=_MAX_IDS)
    test_set_ids: List[UUID4] = Field(default_factory=list, max_length=_MAX_IDS)
    probes: List[PlanProbe] = Field(default_factory=list, max_length=20)
    first_check: Optional[FirstCheck] = None


class DevSessionUpdate(_Strict):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    plan: Optional[SessionPlan] = None
    budget_usd: Budget = Field(default=None, ge=0, le=_MAX_BUDGET_USD)
    approved: Optional[bool] = Field(
        default=None,
        description=(
            "With budget_usd: propose the plan and budget. Only the developer approves, on the "
            "session page."
        ),
    )
    status: Optional[DevSessionStatus] = Field(
        default=None, description="kept ends the session; discarded also deletes what it made"
    )


class DevSessionApproval(_Strict):
    """What the page showed when the developer clicked Approve."""

    budget_usd: float = Field(ge=0, le=_MAX_BUDGET_USD)
    plan_fingerprint: str = Field(max_length=64)


class ApprovalModeChange(_Strict):
    approval_mode: ApprovalMode


class DevSessionEventCreate(_Strict):
    kind: SessionEventKind
    data: dict = Field(description="Shape per kind: see the tool description")


class ReadFile(_Strict):
    path: str = Field(max_length=1024)
    why: Optional[str] = Field(default=None, max_length=500)


class ReadEventData(_Strict):
    files: List[ReadFile] = Field(default_factory=list, max_length=_MAX_FILES)
    summary: Optional[str] = Field(default=None, max_length=2_000)


class ChangeEventData(_Strict):
    files: List[str] = Field(default_factory=list, max_length=_MAX_FILES)
    summary: Optional[str] = Field(default=None, max_length=2_000)
    sha: Optional[str] = Field(default=None, max_length=64)


class NoteEventData(_Strict):
    text: str = Field(min_length=1, max_length=4_000)


class ApprovalEventData(_Strict):
    approved: str = Field(default="plan and budget", max_length=200)
    budget_usd: Budget = Field(default=None, ge=0, le=_MAX_BUDGET_USD)
    reply: Optional[str] = Field(
        default=None, max_length=500, description="The developer's own words approving it"
    )


# --- Responses ---------------------------------------------------------------------------


class StartedProject(BaseModel):
    id: UUID4
    name: str
    created: bool


class Problem(BaseModel):
    code: str
    message: str
    fix: str


class InstanceState(BaseModel):
    kind: str
    model_ready: bool
    problems: List[Problem] = Field(default_factory=list)


class DevSessionStarted(BaseModel):
    session_id: UUID4
    url: str
    project: StartedProject
    instance: InstanceState
    budget_usd: Budget = None
    approval_mode: str
    environment: str = Field(
        "local", description="Where this checkout's agent must register; rhesis connect sets it"
    )


class DevSessionRead(WithPermittedActions):
    """A session in a list: its header only."""

    __resource_type__: ClassVar[Optional[str]] = ResourceType.DEV_SESSION

    model_config = ConfigDict(from_attributes=True)

    id: UUID4
    user_id: UUID4
    project_id: UUID4
    title: str
    status: str
    approval_mode: str
    budget_usd: Budget = None
    created_at: datetime
    ended_at: Optional[datetime] = None


class ApprovalNeeded(BaseModel):
    state: str
    url: str
    next_step: str


class DevSessionUpdated(DevSessionRead):
    """The session after an update; ``approval`` says what happens to a proposed plan."""

    approval: Optional[ApprovalNeeded] = None


class PageApproval(BaseModel):
    state: str = Field(description="approved, needed, no_budget or not_needed")
    budget_usd: Optional[float] = None
    plan_fingerprint: str = Field(description="Send back with the approval")
    approved_budget_usd: Optional[float] = None
    approved_at: Optional[datetime] = None
    can_approve: bool = Field(
        False, description="Only the session's owner, signed in to the app, may approve"
    )
    can_change_mode: bool = Field(False, description="Who may approve may change approval_mode")


class ProjectRef(BaseModel):
    id: UUID4
    name: str


class RepoRef(BaseModel):
    name: str
    key: Optional[str] = None


class DevSessionDetail(DevSessionRead):
    """One session for the agent: about 750 tokens for a typical session and under 1,500 with
    every part at its cap (``service.session_detail``). Events are one line each."""

    project_id: UUID4 = Field(exclude=True)  # project.id says it
    url: str
    request: str
    project: ProjectRef
    repo: RepoRef
    plan: Optional[dict] = None
    events: List[str] = Field(default_factory=list, description="The last 20, oldest first")
    event_count: int = 0
    items: Dict[str, Dict[str, int]] = Field(
        default_factory=dict, description="Counts by role, then entity type"
    )


class PageRepo(RepoRef):
    web_url: Optional[str] = None


class DevSessionPage(DevSessionRead):
    """Everything one session did, for its page (``page.session_page``). Runs and
    comparisons keep the shapes ``get_run_summary`` and ``compare_runs`` return."""

    request: str
    project: ProjectRef
    repo: PageRepo
    spent_usd: float
    budget_stop: Optional[dict] = None
    approval: Optional[PageApproval] = None
    read: Optional[dict] = None
    plan: Optional[dict] = None
    runs: List[dict] = Field(default_factory=list)
    comparisons: List[dict] = Field(default_factory=list)
    changes: List[dict] = Field(default_factory=list)
    notes: List[dict] = Field(default_factory=list)
    items: List[dict] = Field(default_factory=list)


class DevSessionEventCreated(BaseModel):
    event_id: UUID4
