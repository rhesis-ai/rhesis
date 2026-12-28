from typing import Any, Dict, Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    and_,
    case,
    cast,
    func,
    inspect,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import object_session, relationship

from rhesis.backend.app.models.audit_policy import AuditLink, AuditPolicy
from rhesis.backend.app.models.base import Base
from rhesis.backend.app.models.guid import GUID
from rhesis.backend.app.models.mixins import (
    ActivityTrackableMixin,
    CommentsMixin,
    CountsMixin,
    EmbeddableMixin,
    ExampleDataMixin,
    FilesMixin,
    OrganizationMixin,
    ProjectMixin,
    TagsMixin,
    TasksMixin,
)

# Association table for test_set and test
test_test_set_association = Table(
    "test_test_set",
    Base.metadata,
    Column("test_id", GUID(), ForeignKey("test.id"), primary_key=True),
    Column("test_set_id", GUID(), ForeignKey("test_set.id"), primary_key=True),
    Column("user_id", GUID(), ForeignKey("user.id")),
    Column("organization_id", GUID(), ForeignKey("organization.id")),
    info={
        "audit": AuditLink(
            owner="test_set", owner_id="test_set_id", field="tests", linked_id="test_id"
        )
    },
)

# Project metrics attached to one test, judged with its set's or requirement's metrics.
test_metric_association = Table(
    "test_metric",
    Base.metadata,
    Column("test_id", GUID(), ForeignKey("test.id", ondelete="CASCADE"), primary_key=True),
    Column("metric_id", GUID(), ForeignKey("metric.id", ondelete="CASCADE"), primary_key=True),
    Column("user_id", GUID(), ForeignKey("user.id"), nullable=False),
    Column("organization_id", GUID(), ForeignKey("organization.id"), nullable=False, index=True),
    Column("project_id", GUID(), ForeignKey("project.id"), nullable=True, index=True),
    Index("ix_test_metric_metric_id", "metric_id"),
    info={
        "audit": AuditLink(
            owner="test", owner_id="test_id", field="attached_metrics", linked_id="metric_id"
        )
    },
)


SIMULATION_FIELDS = (
    "goal",
    "restrictions",
    "scenario",
    "instructions",
    "contract",
    "min_messages",
    "max_messages",
)


def history_places(messages: Any) -> set:
    """Places of the user messages an assistant message follows: history, never sent."""
    places, place = set(), -1
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "user":
            place += 1
        elif place >= 0:
            places.add(place)
    return places


def simulation_of(test: Any) -> Optional[Dict[str, Any]]:
    """A test's simulation in the API shape, or None when it has none."""
    if not test.simulate:
        return None
    values = {field: getattr(test, field) for field in SIMULATION_FIELDS}
    return {key: value for key, value in values.items() if value is not None}


def expect_of(test: Any) -> Dict[str, Any]:
    """A test's reference values in the API shape: tool calls and each reply's."""
    values = test.expect_data or {}
    return {key: value for key, value in values.items() if value is not None}


# An assistant message written into a test is history, handed over and never sent.
HISTORY_PATH = '$[*] ? (@.role == "assistant")'


class Test(
    Base,
    EmbeddableMixin,
    ActivityTrackableMixin,
    ProjectMixin,
    TagsMixin,
    OrganizationMixin,
    CommentsMixin,
    TasksMixin,
    CountsMixin,
    FilesMixin,
    ExampleDataMixin,
):
    __tablename__ = "test"
    __audit__ = AuditPolicy(
        content=(
            "messages",
            "goal",
            "restrictions",
            "instructions",
            "scenario",
            "contract",
            "expect",
        ),
        plain=("test_metadata", "test_parameters", "metrics"),
    )
    __table_args__ = (
        Index("ix_test_org_created", "organization_id", "created_at"),
        CheckConstraint("jsonb_typeof(messages) = 'array'", name="ck_test_messages_array"),
        CheckConstraint("jsonb_typeof(metrics) = 'array'", name="ck_test_metrics_array"),
        CheckConstraint(
            "origin IN ('document', 'trace', 'probe', 'import')", name="ck_test_origin"
        ),
    )

    user_id = Column(GUID(), ForeignKey("user.id"))
    assignee_id = Column(GUID(), ForeignKey("user.id"))
    owner_id = Column(GUID(), ForeignKey("user.id"))
    parent_id = Column(GUID(), ForeignKey("test.id"))
    topic_id = Column(GUID(), ForeignKey("topic.id"), index=True)
    requirement_id = Column(GUID(), ForeignKey("requirement.id"), index=True)
    origin = Column(String)
    # Named 'test_metadata' to avoid SQLAlchemy's reserved 'metadata' attribute
    test_metadata = Column(JSONB)
    test_parameters = Column(JSONB)
    # Set only by services/explorer/{tests,topics}.py — not client-settable.
    explorer_row = Column(
        Boolean, nullable=False, server_default="false", default=False, index=True
    )
    # Owning metric for a metric-tuning test case. Set only by
    # services/metric_tuning/cases.py — not client-settable. NULL means a normal
    # test; non-NULL hides it from the /tests list.
    metric_id = Column(GUID(), ForeignKey("metric.id"), nullable=True, index=True)

    # The test's shape (rhesis.sdk.spec.TestSpec); read and written through
    # services/test_spec.py, which validates every write.
    messages = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    simulate = Column(Boolean, nullable=False, server_default="false", default=False)
    # The simulation's fields; NULL on a test without one (except a tuning case's goal).
    goal = Column(Text)
    restrictions = Column(Text)
    instructions = Column(Text)
    scenario = Column(Text)
    contract = Column(JSONB)
    min_messages = Column(Integer)
    max_messages = Column(Integer)
    # Reference values: the test's tool_calls and each reply's (replies).
    expect_data = Column(
        "expect", JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict
    )
    metrics = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    language_code = Column(String)

    # Relationships
    user = relationship("User", foreign_keys=[user_id], back_populates="created_tests")
    assignee = relationship("User", foreign_keys=[assignee_id], back_populates="assigned_tests")
    owner = relationship("User", foreign_keys=[owner_id], back_populates="owned_tests")
    parent = relationship("Test", remote_side="[Test.id]", post_update=True)
    children = relationship("Test", foreign_keys=[parent_id], viewonly=True)
    topic = relationship("Topic", back_populates="tests")
    requirement = relationship("Requirement", back_populates="tests")
    test_results = relationship("TestResult", back_populates="test")
    test_sets = relationship(
        "TestSet", secondary=test_test_set_association, back_populates="tests", viewonly=True
    )
    attached_metrics = relationship(
        "Metric",
        secondary=test_metric_association,
        # Deleting a metric keeps its links, so restoring it attaches it again.
        secondaryjoin=("and_(Metric.id == test_metric.c.metric_id, Metric.deleted_at.is_(None))"),
        viewonly=True,
        order_by="Metric.name",
        lazy="selectin",
    )

    # Comment relationship (polymorphic)
    comments = relationship(
        "Comment",
        primaryjoin="and_(Comment.entity_id == foreign(Test.id), Comment.entity_type == 'Test')",
        viewonly=True,
        uselist=True,
    )

    @property
    def sent_messages(self) -> int:
        """User messages the test sends: each assistant message makes the one before it
        history."""
        roles = [m.get("role") for m in self.messages or [] if isinstance(m, dict)]
        return roles.count("user") - roles.count("assistant")

    @property
    def attached_metric_ids(self) -> list:
        return [metric.id for metric in self.attached_metrics]

    @property
    def simulation(self) -> Optional[Dict[str, Any]]:
        return simulation_of(self)

    @property
    def expect(self) -> Dict[str, Any]:
        return expect_of(self)

    @hybrid_property
    def has_simulation(self):
        return self.simulate

    @hybrid_property
    def has_history(self):
        return any(
            isinstance(m, dict) and m.get("role") == "assistant" for m in self.messages or []
        )

    @has_history.expression
    def has_history(cls):
        return func.jsonb_path_exists(cls.messages, cast(HISTORY_PATH, JSONPATH))

    @hybrid_property
    def has_nothing_to_send(self):
        """No messages, no simulation and no metadata, so running it can only error."""
        metadata = self.test_metadata
        return not (self.simulate or self.messages or (isinstance(metadata, dict) and metadata))

    @has_nothing_to_send.expression
    def has_nothing_to_send(cls):
        metadata = cls.test_metadata
        has_metadata = func.coalesce(
            and_(func.jsonb_typeof(metadata) == "object", metadata != func.jsonb_build_object()),
            False,
        )
        return ~or_(cls.simulate, func.jsonb_array_length(cls.messages) > 0, has_metadata)

    @hybrid_property
    def content(self):
        # The first message is always the user's.
        first_input = self.messages[0].get("content") if self.messages else None
        if self.simulate:
            return self.goal or first_input
        return first_input or self.goal

    @content.expression
    def content(cls):
        first_input = cls.messages[0]["content"].astext
        return case(
            (cls.simulate, func.coalesce(cls.goal, first_input)),
            else_=func.coalesce(first_input, cls.goal),
        )

    def to_searchable_text(self) -> str:
        """Text for embeddings and full-text search: what the test says and expects, then its
        topic path and requirement."""
        from .requirement import Requirement
        from .topic import Topic

        sess = object_session(self)
        state = inspect(self)

        def _fk_obj(rel_name, fk_id, model_cls):
            # Checks load state first: this also runs from after_insert/after_update
            # ORM events, where a plain attribute access could trigger a lazy load.
            if rel_name not in state.unloaded:
                related = getattr(self, rel_name)
                if related is not None:
                    return related
            if fk_id is None or sess is None:
                return None
            with sess.no_autoflush:
                return sess.get(model_cls, fk_id)

        topic = _fk_obj("topic", self.topic_id, Topic)
        requirement = _fk_obj("requirement", self.requirement_id, Requirement)

        content = [m.get("content") for m in self.messages or [] if isinstance(m, dict)]
        content += [r.get("response") for r in (self.expect_data or {}).get("replies") or []]
        content += [self.goal, self.instructions, self.scenario, self.restrictions]
        metadata = [
            topic.name if topic else None,
            requirement.name if requirement else None,
        ]
        return " ".join(filter(None, content + metadata))
