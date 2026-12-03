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


SIMULATION_FIELDS = ("instructions", "scenario", "min_turns", "max_turns")


def simulation_of(test: Any) -> Optional[Dict[str, Any]]:
    """A test's simulation in the API shape, or None when it doesn't simulate."""
    if not test.simulate:
        return None
    values = {field: getattr(test, field) for field in SIMULATION_FIELDS}
    return {key: value for key, value in values.items() if value is not None}


def expect_of(test: Any) -> Dict[str, Any]:
    """A test's test-level expectations in the API shape."""
    values = {**(test.expect_data or {}), "goal": test.goal, "restrictions": test.restrictions}
    return {key: value for key, value in values.items() if value is not None}


# A turn with a reply is given: written history, never sent to the endpoint.
GIVEN_TURN_PATH = "$[*] ? (@.reply != null)"


def runs_as_conversation(test: Any) -> bool:
    """Whether a test's run is judged as a conversation. One sent turn alone is judged as a
    single response, as single-turn tests always were."""
    turns = test.turns or []
    return bool(test.simulate) or len(turns) != 1 or turns[0].get("reply") is not None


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
        content=("turns", "goal", "restrictions", "instructions", "scenario", "expect"),
        plain=("test_configuration", "test_metadata", "test_parameters", "metrics"),
    )
    __table_args__ = (
        Index("ix_test_org_created", "organization_id", "created_at"),
        CheckConstraint("jsonb_typeof(turns) = 'array'", name="ck_test_turns_array"),
        CheckConstraint("jsonb_typeof(metrics) = 'array'", name="ck_test_metrics_array"),
    )

    prompt_id = Column(GUID(), ForeignKey("prompt.id"))
    test_type_id = Column(GUID(), ForeignKey("type_lookup.id"))
    priority = Column(Integer)
    user_id = Column(GUID(), ForeignKey("user.id"))
    assignee_id = Column(GUID(), ForeignKey("user.id"))
    owner_id = Column(GUID(), ForeignKey("user.id"))
    # Configuration for test execution
    test_configuration = Column(JSONB)
    parent_id = Column(GUID(), ForeignKey("test.id"))
    topic_id = Column(GUID(), ForeignKey("topic.id"), index=True)
    requirement_id = Column(GUID(), ForeignKey("requirement.id"), index=True)
    category_id = Column(GUID(), ForeignKey("category.id"), index=True)
    status_id = Column(GUID(), ForeignKey("status.id"))
    source_id = Column(GUID(), ForeignKey("source.id"))
    # Test source info (origin, inputs, context)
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
    turns = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    simulate = Column(Boolean, nullable=False, server_default="false", default=False)
    goal = Column(Text)
    restrictions = Column(Text)
    instructions = Column(Text)
    scenario = Column(Text)
    min_turns = Column(Integer)
    max_turns = Column(Integer)
    # The test-level expect beyond goal and restrictions: tool_calls and contract.
    expect_data = Column(
        "expect", JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict
    )
    metrics = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list)
    language_code = Column(String)

    # Relationships
    prompt = relationship("Prompt", back_populates="tests")
    test_type = relationship("TypeLookup", back_populates="tests")
    user = relationship("User", foreign_keys=[user_id], back_populates="created_tests")
    assignee = relationship("User", foreign_keys=[assignee_id], back_populates="assigned_tests")
    owner = relationship("User", foreign_keys=[owner_id], back_populates="owned_tests")
    parent = relationship("Test", remote_side="[Test.id]", post_update=True)
    children = relationship("Test", foreign_keys=[parent_id], viewonly=True)
    topic = relationship("Topic", back_populates="tests")
    requirement = relationship("Requirement", back_populates="tests")
    category = relationship("Category", back_populates="tests")
    status = relationship("Status", back_populates="tests")
    source = relationship("Source", back_populates="tests")
    test_results = relationship("TestResult", back_populates="test")
    test_sets = relationship(
        "TestSet", secondary=test_test_set_association, back_populates="tests", viewonly=True
    )

    # Comment relationship (polymorphic)
    comments = relationship(
        "Comment",
        primaryjoin="and_(Comment.entity_id == foreign(Test.id), Comment.entity_type == 'Test')",
        viewonly=True,
        uselist=True,
    )

    @property
    def simulation(self) -> Optional[Dict[str, Any]]:
        return simulation_of(self)

    @property
    def expect(self) -> Dict[str, Any]:
        return expect_of(self)

    @hybrid_property
    def is_conversation(self):
        return runs_as_conversation(self)

    @is_conversation.expression
    def is_conversation(cls):
        return or_(
            cls.simulate,
            func.jsonb_array_length(cls.turns) != 1,
            # ->> reads a JSON null as SQL NULL, as ``reply is not None`` does.
            cls.turns[0]["reply"].astext.isnot(None),
        )

    @hybrid_property
    def has_given_turns(self):
        return any(turn.get("reply") is not None for turn in self.turns or [])

    @has_given_turns.expression
    def has_given_turns(cls):
        return func.jsonb_path_exists(cls.turns, cast(GIVEN_TURN_PATH, JSONPATH))

    @hybrid_property
    def content(self):
        first_input = self.turns[0].get("input") if self.turns else None
        if self.simulate:
            return self.goal or first_input
        return first_input or self.goal

    @content.expression
    def content(cls):
        first_input = cls.turns[0]["input"].astext
        return case(
            (cls.simulate, func.coalesce(cls.goal, first_input)),
            else_=func.coalesce(first_input, cls.goal),
        )

    def to_searchable_text(self) -> str:
        """Text for embeddings and full-text search: what the test says and expects, then its
        topic, requirement and category."""
        from .category import Category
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
        category = _fk_obj("category", self.category_id, Category)

        content = []
        for turn in self.turns or []:
            content += [turn.get("input"), (turn.get("expect") or {}).get("response")]
        content += [self.goal, self.instructions, self.scenario, self.restrictions]
        metadata = [
            topic.name if topic else None,
            requirement.name if requirement else None,
            category.name if category else None,
        ]
        return " ".join(filter(None, content + metadata))
