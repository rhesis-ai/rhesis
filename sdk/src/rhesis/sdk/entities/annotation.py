from __future__ import annotations

import hashlib
import re
from enum import Enum
from typing import TYPE_CHECKING, Any, ClassVar, Dict, List, Optional, Union

from pydantic import BaseModel

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors
from rhesis.sdk.entities.status import Status

if TYPE_CHECKING:
    from rhesis.sdk.entities.trace import Trace

ENDPOINT = Endpoints.ANNOTATIONS

# One page of the entity-scoped route. Paging continues past this, so a parent
# with more annotations than the page size is read whole rather than truncated.
_PAGE_SIZE = 100


class AnnotatableEntity(str, Enum):
    """What an annotation can be attached to.

    A ``str`` enum so the plain strings keep working: ``entity_type="TestResult"``
    and ``entity_type=AnnotatableEntity.TEST_RESULT`` are the same value.
    """

    TEST_RESULT = "TestResult"
    TRACE = "Trace"
    TEST = "Test"

    # Without this, str() and f-strings render "AnnotatableEntity.TEST_RESULT"
    # rather than the value, which would put that in a URL and a request body.
    __str__ = str.__str__


class Verdict(str, Enum):
    """The verdicts a caller can name instead of resolving a status id."""

    PASS = "pass"
    FAIL = "fail"

    __str__ = str.__str__


# Each verdict is a status row of a given entity type: Pass/Fail are the ones every
# organization already has for results. Resolving on the name alone would break the
# day a second entity type gets a status called "Fail".
_VERDICT_STATUS = {
    Verdict.PASS: ("Pass", "TestResult"),
    Verdict.FAIL: ("Fail", "TestResult"),
}

# (who we are talking to, verdict) -> status id, filled on first use. Status ids
# are per organization, so the key has to carry the credentials as well as the
# verdict: ``api_key`` is a module-level variable a caller can reassign, so one
# process can address two organizations and would otherwise get the first one's
# id for the second one's annotation. The key is hashed rather than stored, so
# this module-level dict never holds the secret itself.
_verdict_cache: Dict[tuple, str] = {}


def _client_identity(client: APIClient) -> tuple:
    # str() because this must not be the thing that raises: it only builds a
    # cache key, and a client handed in by a caller may hold anything.
    digest = hashlib.sha256(str(client.api_key or "").encode("utf-8")).hexdigest()[:16]
    return (str(client.base_url), digest)


def _refuse_tuning_case(entity_type: Union[AnnotatableEntity, str], metric: Optional[str]) -> None:
    # A Test judged on one metric is a tuning judgement, which also records the verdict
    # it was made against; without that, tuning reads it as stale the moment it lands.
    if str(entity_type) == AnnotatableEntity.TEST.value and metric is not None:
        raise ValueError(
            "A test judged on one metric is a metric tuning decision, made in the "
            "platform's tuning flow. Annotate the test as a whole, or a test result's metric."
        )


def _target(metric: Optional[str], reply: Optional[Union[int, str]]) -> tuple:
    if metric and reply is not None:
        raise ValueError("An annotation targets a metric or a reply, not both")
    if metric:
        return "metric", metric
    if reply is not None:
        return "reply", reply_reference(reply)
    return None, None


def resolve_verdict(verdict: Union[Verdict, str], client: Optional[APIClient] = None) -> str:
    """The status id for a named verdict, e.g. ``"fail"``.

    Cached per process, per organization. Raises ``ValueError`` for an unknown
    name, listing the ones that exist, and for a verdict the organization has no
    status row for.
    """
    try:
        key = Verdict(str(verdict).strip().lower())
    except ValueError:
        known = ", ".join(v.value for v in Verdict)
        raise ValueError(f"Unknown verdict {verdict!r}. Expected one of: {known}") from None

    client = client or APIClient()
    cache_key = (*_client_identity(client), key)
    if cache_key in _verdict_cache:
        return _verdict_cache[cache_key]

    name, entity_type = _VERDICT_STATUS[key]
    # Filtered by entity type and matched on the name here, rather than with a
    # name filter, which would mean interpolating into OData.
    #
    # Paged rather than read in one call: /statuses/ defaults to ten rows sorted
    # newest first, and the verdicts are seeded, so they are the oldest rows of
    # their entity type. An organization that had added ten statuses of its own
    # would push Pass and Fail off the first page and this would report that they
    # do not exist.
    skip = 0
    while True:
        page = (
            client.send_request(
                endpoint=Endpoints.STATUSES,
                method=Methods.GET,
                params={"entity_type": entity_type, "skip": skip, "limit": _PAGE_SIZE},
            )
            or []
        )
        for row in page:
            if str(row.get("name", "")).strip().lower() == name.lower():
                _verdict_cache[cache_key] = row["id"]
                return row["id"]
        if len(page) < _PAGE_SIZE:
            break
        skip += _PAGE_SIZE

    raise ValueError(
        f"No '{name}' status exists for entity type '{entity_type}' in this organization."
    )


def reply_reference(reply: Union[int, str]) -> str:
    """The canonical reference for a reply, e.g. ``2`` or ``"reply 2"`` -> ``"Reply 2"``.

    The stored reference is what the platform groups and displays a judgement by:
    ``annotation_summary`` keys entries as ``"{target_type}:{reference}"``, so a
    reply recorded as ``"2"`` becomes a second entry for the same reply rather than
    superseding the first. The backend applies the override either way, since it
    reads the digits out, which is exactly what would make the mismatch quiet.
    """
    digits = re.sub(r"\D", "", str(reply))
    if not digits:
        raise ValueError(f"Could not read a reply number from {reply!r}. Expected 2 or 'Reply 2'.")
    return f"Reply {int(digits)}"


class AnnotationUser(BaseModel):
    """Who wrote or resolved an annotation."""

    id: Optional[str] = None
    name: Optional[str] = None
    given_name: Optional[str] = None
    family_name: Optional[str] = None
    email: Optional[str] = None


class AnnotationContext(BaseModel):
    """Where the annotated entity sits, so a caller can link back to it.

    `trace_db_id` is the span's row id and `trace_id` the OTEL hex; only the
    former addresses a trace page.
    """

    project_id: Optional[str] = None
    test_run_id: Optional[str] = None
    test_run_name: Optional[str] = None
    test_set_id: Optional[str] = None
    test_result_id: Optional[str] = None
    requirement_id: Optional[str] = None
    requirement_name: Optional[str] = None
    trace_id: Optional[str] = None
    trace_db_id: Optional[str] = None
    span_name: Optional[str] = None


class Annotation(BaseEntity):
    """A human judgement on a test result, a trace or a test.

    Annotations are their own entity, linked to a parent by
    ``(entity_type, entity_id)``. A Pass/Fail verdict on a TestResult or Trace
    overrides that parent's automated outcome, so creating one is a write
    against the parent as much as against the annotation.

    ``target_type`` / ``target_reference`` say what within the parent is being
    judged: the entity itself, one ``metric`` by name, or one ``reply``. Leave
    them unset for an entity-level judgement and the backend fills in the right
    entity-level target for the parent type.
    """

    endpoint: ClassVar[Endpoints] = ENDPOINT
    # The parent address is checked separately: it is entity_id or trace_id,
    # which a flat required-field list cannot express.
    _push_required_fields: ClassVar[tuple[str, ...]] = ("entity_type", "status_id")
    # Server-owned or absent from the write schemas; dropped before a push so
    # the body says only what a caller may actually set.
    _read_only_fields: ClassVar[tuple[str, ...]] = (
        "status",
        "user_id",
        "user",
        "resolved_at",
        "resolved_by_id",
        "resolved_by",
        "created_at",
        "updated_at",
        "context",
    )
    # Fixed at creation: an annotation cannot be re-parented.
    _create_only_fields: ClassVar[tuple[str, ...]] = ("entity_type", "entity_id", "trace_id")

    entity_type: Optional[str] = None
    entity_id: Optional[str] = None
    # An OTEL trace id, for a caller that produced the trace and never saw the
    # span row id it was stored under. The server resolves it to that row, so
    # it stands in for ``entity_id`` on a Trace rather than adding a field to it.
    trace_id: Optional[str] = None
    target_type: Optional[str] = None
    target_reference: Optional[str] = None
    status_id: Optional[str] = None
    status: Optional[Status] = None
    comments: Optional[str] = None
    resolved: Optional[bool] = None
    attributes: Optional[Dict[str, Any]] = None
    user_id: Optional[str] = None
    user: Optional[AnnotationUser] = None
    resolved_at: Optional[str] = None
    resolved_by_id: Optional[str] = None
    resolved_by: Optional[AnnotationUser] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    # Populated by the list and entity routes, absent on a plain get.
    context: Optional[AnnotationContext] = None
    id: Optional[str] = None

    @handle_http_errors
    def push(self) -> Optional[Dict[str, Any]]:
        """Save the annotation.

        Responses carry the target flat as ``target_type`` / ``target_reference``,
        but the write endpoints take it nested under ``target``. Sending the flat
        pair would be accepted and silently ignored, leaving an annotation
        targeted at the whole entity rather than the metric or reply it named, so
        the remap happens here rather than at each call site.

        The parent and the verdict are required to create, not to update, so
        ``Annotation(id=..., resolved=True).push()`` resolves one by id without
        hydrating the rest of it first.
        """
        data = self.model_dump(mode="json", exclude_none=True)
        if self.id is None:
            self._validate_push_requirements()
            self._validate_parent_address()

        target_type = data.pop("target_type", None)
        data.pop("target_reference", None)
        if target_type is not None:
            data["target"] = {"type": target_type, "reference": self.target_reference}

        for field in self._read_only_fields:
            data.pop(field, None)

        entity_id = data.pop("id", None)
        data.pop("nano_id", None)

        if entity_id is not None:
            for field in self._create_only_fields:
                data.pop(field, None)
            response = self._update(entity_id, data)
        else:
            response = self._create(data)
            self.id = response["id"]
            if self.entity_id is None and response.get("entity_id"):
                self.entity_id = response["entity_id"]

        return response

    def _validate_parent_address(self) -> None:
        """One way of naming the parent, and the hex only for a trace.

        A 32-character hex string also parses as a UUID, so a trace id passed
        as ``entity_id`` reaches the server, matches no row and comes back as a
        404 about a missing trace. Saying which field it belongs in is more use
        than that.
        """
        if self.entity_id and self.trace_id:
            raise ValueError("Give entity_id or trace_id, not both")
        if not self.entity_id and not self.trace_id:
            raise ValueError(
                "An annotation needs entity_id, or trace_id when the parent is a Trace"
            )
        if self.trace_id and self.entity_type != AnnotatableEntity.TRACE.value:
            raise ValueError(
                f"trace_id names a Trace, but entity_type is {self.entity_type!r}. "
                f"A {self.entity_type} is addressed by entity_id"
            )

    def get_trace(self) -> Optional["Trace"]:
        """The trace this annotation sits on, with its span tree, or None if not on one.

        An annotation on a span returns the trace that holds the span. Uses the
        ids in ``context`` when the response carried them (the list and entity
        routes do, a plain get does not) and resolves the span row otherwise.
        """
        from rhesis.sdk.entities.trace import Spans, Traces

        if self.entity_type != AnnotatableEntity.TRACE.value:
            return None
        # A trace in no project has no project_id to read it back by.
        if self.context is not None and self.context.trace_id and self.context.project_id:
            return Traces.pull(self.context.trace_id, project_id=self.context.project_id)
        if not self.entity_id:
            raise ValueError(f"Annotation {self.id} is on a trace but carries no entity_id")
        return Spans.trace_for(self.entity_id)

    def resolve(self) -> "Annotation":
        """Close this annotation, the disagreement having been handled."""
        return self._set_resolved(True)

    def reopen(self) -> "Annotation":
        """Reopen this annotation, it needing attention again."""
        return self._set_resolved(False)

    def _set_resolved(self, resolved: bool) -> "Annotation":
        if not self.id:
            raise ValueError("Annotation must have an id to resolve or reopen")
        # Sent as its own update rather than by pushing the whole object, so this
        # cannot carry along an edit the caller made to a field by accident.
        Annotation(id=self.id, resolved=resolved).push()
        self.resolved = resolved
        return self


class Annotations(BaseCollection):
    endpoint = ENDPOINT
    entity_class = Annotation

    @classmethod
    def _paged(cls, url_params: Optional[str], params: Dict[str, Any]) -> List[Annotation]:
        """Read every page, since a silent first-page truncation is worse than a second call."""
        client = APIClient()
        found: List[Annotation] = []
        skip = 0
        while True:
            response = client.send_request(
                endpoint=cls.endpoint,
                method=Methods.GET,
                url_params=url_params,
                params={**params, "skip": skip, "limit": _PAGE_SIZE},
            )
            page = response or []
            found.extend(Annotation.model_validate(item) for item in page)
            if len(page) < _PAGE_SIZE:
                return found
            skip += _PAGE_SIZE

    @classmethod
    def create(
        cls,
        entity_type: Union[AnnotatableEntity, str],
        entity_id: str,
        verdict: Union[Verdict, str],
        comment: Optional[str] = None,
        *,
        metric: Optional[str] = None,
        reply: Optional[Union[int, str]] = None,
        attributes: Optional[Dict[str, Any]] = None,
    ) -> Annotation:
        """Record a judgement, naming the verdict rather than resolving a status id.

        The generic form behind every ``annotate()`` method, addressed by the
        parent's row id. A span's row id addresses that span; to judge a whole
        trace by its OTEL hex id, use ``create_for_trace_id``.

        ``metric`` and ``reply`` are mutually exclusive: an annotation judges one
        thing. Naming neither judges the parent as a whole.
        """
        return cls._record(
            entity_type,
            verdict,
            comment,
            metric=metric,
            reply=reply,
            attributes=attributes,
            entity_id=str(entity_id),
        )

    @classmethod
    def create_for_trace_id(
        cls,
        trace_id: str,
        verdict: Union[Verdict, str],
        comment: Optional[str] = None,
        *,
        metric: Optional[str] = None,
        reply: Optional[Union[int, str]] = None,
    ) -> Annotation:
        """Record a judgement on a whole trace, given its OTEL hex ``trace_id``.

        The server resolves the hex to the trace's root span, so the caller never
        needs the row id. Raises if the trace has not been ingested yet.
        """
        return cls._record(
            AnnotatableEntity.TRACE, verdict, comment, metric=metric, reply=reply, trace_id=trace_id
        )

    @classmethod
    def _record(
        cls,
        entity_type: Union[AnnotatableEntity, str],
        verdict: Union[Verdict, str],
        comment: Optional[str],
        *,
        metric: Optional[str],
        reply: Optional[Union[int, str]],
        attributes: Optional[Dict[str, Any]] = None,
        entity_id: Optional[str] = None,
        trace_id: Optional[str] = None,
    ) -> Annotation:
        target_type, reference = _target(metric, reply)
        _refuse_tuning_case(entity_type, metric)
        annotation = Annotation(
            entity_type=str(entity_type),
            entity_id=entity_id,
            trace_id=trace_id,
            status_id=resolve_verdict(verdict),
            comments=comment,
            target_type=target_type,
            target_reference=reference,
            attributes=attributes,
        )
        annotation.push()
        return annotation

    @classmethod
    def for_trace(cls, trace_db_id: str) -> List[Annotation]:
        """Every annotation on one trace.

        ``trace_db_id`` is the span's row id, which is what addresses a trace --
        the OTEL hex ``trace_id`` does not.
        """
        return cls.for_entity(AnnotatableEntity.TRACE, trace_db_id)

    @classmethod
    def for_entity(
        cls, entity_type: Union[AnnotatableEntity, str], entity_id: str
    ) -> List[Annotation]:
        """Every annotation on one parent.

        Uses the entity-scoped route rather than a filter over the whole list,
        which is what the UI panels read.
        """
        return cls._paged(f"entity/{entity_type}/{entity_id}", {})

    @classmethod
    def for_trace_id(cls, trace_id: str) -> List[Annotation]:
        """Every annotation on the trace with this OTEL trace id.

        The counterpart to ``for_trace`` for a caller holding the 32-character
        hex rather than a span row id. Covers annotations on any span of the
        trace, not only the root, since the question is about the trace rather
        than one operation inside it.
        """
        return cls._paged(
            None, {"trace_id": trace_id, "sort_by": "updated_at", "sort_order": "desc"}
        )

    @classmethod
    def for_test_run(cls, test_run_id: str) -> List[Annotation]:
        """Every annotation left anywhere in a test run, newest first.

        Covers the run's test results and the traces it produced, which is why
        it is a server-side parameter rather than a client-side join.
        """
        return cls._paged(
            None, {"test_run_id": test_run_id, "sort_by": "updated_at", "sort_order": "desc"}
        )

    @classmethod
    def for_test_set(cls, test_set_id: str) -> List[Annotation]:
        """Every annotation whose parent ran under the given test set."""
        return cls._paged(
            None, {"test_set_id": test_set_id, "sort_by": "updated_at", "sort_order": "desc"}
        )

    @classmethod
    def for_endpoint(cls, endpoint_id: str) -> List[Annotation]:
        """Every annotation whose parent ran against the given endpoint."""
        return cls._paged(
            None, {"endpoint_id": endpoint_id, "sort_by": "updated_at", "sort_order": "desc"}
        )

    @classmethod
    def for_metric(cls, metric: str) -> List[Annotation]:
        """Every judgement about one metric, given its name or its id.

        Two kinds are filed differently and both come back: a judgement on a
        metric within a test result or trace names the metric, while a metric
        tuning judgement names the metric's id, so renaming it does not orphan
        the judgements people made. The tuning ones are the judgements about
        whether the metric itself is any good.
        """
        return cls._paged(None, {"metric": metric, "sort_by": "updated_at", "sort_order": "desc"})

    @classmethod
    def for_annotator(cls, annotator_id: str) -> List[Annotation]:
        """Annotations created by a specific user."""
        return cls._paged(
            None, {"annotator_id": annotator_id, "sort_by": "updated_at", "sort_order": "desc"}
        )

    @classmethod
    def for_requirement(cls, requirement_id: str) -> List[Annotation]:
        """Annotations on test results linked to a specific requirement."""
        return cls._paged(
            None, {"requirement_id": requirement_id, "sort_by": "updated_at", "sort_order": "desc"}
        )

    @classmethod
    def for_date_range(
        cls, date_from: Optional[str] = None, date_to: Optional[str] = None
    ) -> List[Annotation]:
        """Annotations updated within a date range (ISO date strings, e.g. '2026-01-15')."""
        params: Dict[str, Any] = {"sort_by": "updated_at", "sort_order": "desc"}
        if date_from:
            params["date_from"] = date_from
        if date_to:
            params["date_to"] = date_to
        return cls._paged(None, params)
