from sqlalchemy import (
    Boolean,
    Column,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    and_,
    case,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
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
        plain=("test_configuration", "test_metadata", "test_parameters", "content_hash")
    )
    __table_args__ = (
        Index("ix_test_org_created", "organization_id", "created_at"),
        Index(
            "uq_test_version",
            "file_test_set_id",
            "key",
            "content_hash",
            unique=True,
            postgresql_where=text("file_test_set_id IS NOT NULL"),
        ),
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
    # For a test kept in a file: its key there, a hash of its content, and the file's test
    # set. Each edited version is its own row; test_test_set holds the current ones. Set only
    # when the file is synced, not client-settable.
    key = Column(String(100), nullable=True)
    content_hash = Column(String(64), nullable=True)
    file_test_set_id = Column(GUID(), ForeignKey("test_set.id", ondelete="SET NULL"), nullable=True)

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

    @hybrid_property
    def content(self):
        if self.test_configuration and self.test_configuration.get("goal"):
            return self.test_configuration["goal"]
        return self.prompt.content if self.prompt else None

    @content.expression
    def content(cls):
        from .prompt import Prompt

        # Mirror Python semantics: treat NULL and empty-string goal as absent
        goal_is_present = and_(
            cls.test_configuration["goal"].astext.isnot(None),
            cls.test_configuration["goal"].astext != "",
        )
        return case(
            (goal_is_present, cls.test_configuration["goal"].astext),
            else_=select(Prompt.content)
            .where(Prompt.id == cls.prompt_id)
            .correlate(cls)
            .scalar_subquery(),
        )

    def to_searchable_text(self) -> str:
        """
        Generate searchable text from test fields for embeddings and full-text search.

        Handles both test types:
        - Single-turn: Uses prompt.content and expected_response
        - Multi-turn: Uses test_configuration (goal, instructions, scenario, etc.)
        """
        from rhesis.backend.app.constants import TestType
        from rhesis.backend.jobs.execution.modes import get_test_type

        from .category import Category
        from .prompt import Prompt
        from .requirement import Requirement
        from .topic import Topic

        test_type = get_test_type(self)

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
        prompt = _fk_obj("prompt", self.prompt_id, Prompt)

        # Common metadata for both types
        metadata = [
            topic.name if topic else None,
            requirement.name if requirement else None,
            category.name if category else None,
        ]

        if test_type == TestType.MULTI_TURN:
            # Multi-turn: extract from test_configuration
            test_config = self.test_configuration or {}
            content = [
                test_config.get("goal"),
                test_config.get("instructions"),
                test_config.get("scenario"),
                test_config.get("restrictions"),
                test_config.get("context"),
            ]
        else:  # SINGLE_TURN (default)
            # Single-turn: extract from prompt
            content = [
                prompt.content if prompt else None,
                prompt.expected_response if prompt else None,
            ]

        return " ".join(filter(None, content + metadata))
