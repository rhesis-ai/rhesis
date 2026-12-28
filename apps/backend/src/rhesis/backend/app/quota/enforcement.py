"""The single blocking rule quota enforcement uses, wherever it fires.

:func:`check_quota` reads exactly one resource's usage against its policy
and returns a verdict; it never raises. :func:`enforce_quota` wraps it and
raises :class:`QuotaExceededError` when blocked -- the one call both
``auth/quota_gates.py`` (the HTTP dependency) and
``utils/user_model_utils.py`` (the pre-call token gate) use, so a request
blocked at a route and a model resolution blocked inside a Celery task
hit identical logic and produce an identical error shape (see
``error_handlers.py``, which maps :class:`QuotaExceededError` to the 402
response both paths share).

Deliberately not :func:`~rhesis.backend.app.services.usage.get_usage_summary`:
that computes every :class:`QuotaResource`, including three ``COUNT(*)``
queries for stock resources a given check does not care about. A gate that
runs on every execute/generate request, and on every hosted-model call,
should not pay for six resources to answer a question about one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from rhesis.backend.app.database import advisory_xact_lock
from rhesis.backend.app.error_handlers import (
    PublicHTTPException,
    UserFacingError,
    public_message,
)
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.usage import Usage
from rhesis.backend.app.quota import QuotaRegistry, QuotaResource, resource_label
from rhesis.backend.app.scope import bypass_tenant_filter
from rhesis.backend.app.services.usage import (
    _STOCK_COUNTERS,
    FLOW_KIND,
    STOCK_KIND,
    _current_period,
    dispatch_accrual,
    release_usage,
    reserve_usage,
)
from rhesis.backend.app.utils.model_errors import (
    ModelConfigurationError,
    ModelNotConfiguredError,
    describe_model_error,
    provider_status,
)
from rhesis.errors import RebuiltFromInitArgs

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QuotaVerdict:
    """The outcome of checking one org's usage of one resource.

    :param resource: the resource that was checked.
    :param used: current usage (a live count for stock resources, the
        current billing period's accrued total for flow resources).
    :param limit: the tier's cap for this resource, or ``None`` if unlimited.
    :param allowed: whether the request may proceed.
    :param over_limit: whether *used* has reached *limit*, independent of
        *allowed*. ``over_limit and allowed`` is exactly the soft-overage
        grace band: past the advertised limit but not yet at the hard
        ceiling. ``over_limit`` is always ``False`` when *limit* is ``None``.
    :param kind: ``"flow"`` or ``"stock"`` -- same split as
        :func:`~rhesis.backend.app.services.usage.get_usage_summary`, so a
        402 body can be classified identically to a `GET /usage` row
        without the frontend re-deriving the split.
    :param period_end: ISO date the current billing period ends, so a
        blocked flow resource can be told when it resets without a second
        round trip to `GET /usage`. ``None`` for a stock resource: seats,
        projects and endpoints are live counts that never reset, so a
        period end would be a meaningless date on the wire.
    :param requested: how many units the request would consume.
    :param remaining: units left before the ceiling, or ``None`` if unlimited.
    """

    resource: QuotaResource
    used: int
    limit: Optional[int]
    allowed: bool
    over_limit: bool
    kind: str
    period_end: Optional[str]
    requested: int = 1
    remaining: Optional[int] = None


class QuotaExceededError(RebuiltFromInitArgs, Exception):
    """*resource* is at or past its enforceable ceiling; the request is blocked.

    A domain exception, not an ``HTTPException``: the token gate in
    ``user_model_utils.py`` can run inside a Celery task (metric evaluation
    resolves models there), where there is no HTTP response to raise into.
    Both that gate and the HTTP dependency in ``auth/quota_gates.py`` raise
    this and let it propagate; the global handler registered in ``main.py``
    is what turns it into a 402 when it reaches a request, and the Celery
    task boundary is what turns it into a failed task when it doesn't.

    A caller wrapped by a decorator that catches bare ``Exception`` before
    it reaches that global handler (``@handle_database_exceptions``, at
    least once so far -- see ``routers/user.py:create_user``) cannot rely
    on this propagating cleanly, and must catch it and build the response
    itself via :func:`quota_exceeded_response_body` instead.
    """

    def __init__(self, verdict: QuotaVerdict) -> None:
        self.verdict = verdict
        super().__init__(
            f"Quota exceeded for {verdict.resource.value}: {verdict.used}/{verdict.limit} used"
        )


def quota_exceeded_response_body(verdict: QuotaVerdict) -> dict:
    """Build the JSON body every 402 quota response shares.

    Single source of truth so the shape can't drift between the global
    ``QuotaExceededError`` handler in ``main.py`` and any call site that
    must build the response itself instead of letting the exception
    propagate there (see the note on :class:`QuotaExceededError`).
    """
    resource_display = resource_label(verdict.resource)
    is_stock = verdict.resource in _STOCK_COUNTERS
    suffix = "" if is_stock else " for this period"
    if verdict.requested > 1 and verdict.remaining:
        message = (
            f"This needs {verdict.requested:,} {resource_display}, but your organization "
            f"has {verdict.remaining:,} left{suffix}."
        )
    else:
        message = f"Your organization is at its {resource_display} limit{suffix}."
    return {
        "error": "quota_exceeded",
        "resource": verdict.resource.value,
        "used": verdict.used,
        "limit": verdict.limit,
        "kind": verdict.kind,
        "period_end": verdict.period_end,
        "requested": verdict.requested,
        "remaining": verdict.remaining,
        "message": message,
    }


def stream_error_message(e: Exception) -> str:
    """Turn an exception caught mid-stream into a plain string, for a
    streaming pipeline emitting a ``{"type": "error", "message": ...}``
    NDJSON event rather than a structured 402 body.

    Why every streaming generator needs this: a ``StreamingResponse``
    sends its 200 OK before pulling the first item out of the generator.
    Anything raised before the first ``yield`` -- most notably the
    MODEL_TOKENS pre-call gate in ``user_model_utils.py`` raising
    :class:`QuotaExceededError`, but any resolution failure has the same
    shape -- used to propagate straight out with no clean 402 left to
    send; the stream just aborted with no event ever reaching the
    frontend, which reads as a request that hangs forever with no
    explanation. Wrapping that setup code in one try/except per
    generator and yielding an event built from this function's return
    value is the fix. Also used for errors reported inside a normal response
    body and for the reason stored on a failed generation.

    Never returns raw exception text, which can quote the request a provider rejected.
    Keeps text written for the user, describes a provider failure by its HTTP status, and
    is generic otherwise. Checks causes (``raise ... from``) too; a database error among
    them always gives the generic message. Log the original at the call site.
    """
    chain = _cause_chain(e)
    if any(isinstance(error, SQLAlchemyError) for error in chain):
        return public_message(500)
    for error in chain:
        text = _user_facing_text(error)
        if text is not None:
            return text
    for error in chain:
        if isinstance(error, TimeoutError):
            return public_message(504)
        if provider_status(error) is not None:
            return describe_model_error(error)
    return public_message(500)


def _cause_chain(e: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    current: Optional[BaseException] = e
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__
    return chain


def _user_facing_text(e: BaseException) -> Optional[str]:
    """The message of an error whose text is meant for the user, else None."""
    # Imported here to avoid an import cycle, and so Polyphemus, which never calls this,
    # can import the module without the SDK.
    from rhesis.backend.app.services.invokers.common.errors import (
        INTERNAL_ERROR_TYPE,
        EndpointInvocationError,
    )
    from rhesis.sdk.models.base import ModelCallRefused
    from rhesis.sdk.synthesizers.base import TestGenerationError

    if isinstance(e, QuotaExceededError):
        return quota_exceeded_response_body(e.verdict)["message"]
    if isinstance(e, (UserFacingError, ModelConfigurationError, ModelNotConfiguredError)):
        return e.message
    if isinstance(e, ModelCallRefused):
        return e.args[0] if e.args else None
    if isinstance(e, TestGenerationError):
        return e.reason
    if isinstance(e, EndpointInvocationError):
        return public_message(500) if e.error_type == INTERNAL_ERROR_TYPE else e.message
    if isinstance(e, HTTPException):
        # The same rule as the global handler: a 5xx detail is hidden unless marked public.
        if e.status_code >= 500 and not isinstance(e, PublicHTTPException):
            return public_message(e.status_code)
        detail = e.detail.get("message") if isinstance(e.detail, dict) else e.detail
        return detail if isinstance(detail, str) else public_message(e.status_code)
    return None


def _read_usage(db: Session, org_id: str, resource: QuotaResource) -> int:
    """Read current usage for exactly one resource.

    Stock resources (seats, projects, endpoints) are a live ``COUNT(*)`` via
    the same ``_STOCK_COUNTERS`` map ``get_usage_summary`` uses. Flow
    resources are a single targeted row lookup for the current billing
    period, not the batch-all-resources query ``get_usage_summary`` runs --
    a quota check only ever needs one number.
    """
    counter = _STOCK_COUNTERS.get(resource)
    if counter is not None:
        return counter(db, org_id)

    period_start, _period_end = _current_period()
    # Explicit org_id filter; bypass the ORM auto-filter which may carry a different tenant.
    with bypass_tenant_filter():
        used = (
            db.query(Usage.used)
            .filter(
                Usage.organization_id == org_id,
                Usage.resource == resource.value,
                Usage.period_start == period_start,
            )
            .scalar()
        )
    return used or 0


def _lock_quota(db: Session, org_id: str, resource: QuotaResource) -> None:
    """Serialize check-and-create of *resource* for *org_id* until *db* commits.

    Transaction-scoped, so it is released by the commit that makes the new
    row visible to the next counter (or by the rollback of a failed request).
    Re-entrant within one session, so a nested check on the same session
    does not wait on itself.
    """
    advisory_xact_lock(db, f"quota:{org_id}:{resource.value}")


def check_quota(
    db: Session,
    org_id: str,
    org: Optional[Organization],
    resource: QuotaResource,
    amount: int = 1,
    reserved: int = 0,
    serialize: bool = False,
) -> QuotaVerdict:
    """Return whether *org_id* may consume *amount* more of *resource*. Never raises.

    Blocking rule, with ``ceiling = policy.ceiling_for(limit)``:

    - ``limit is None`` -> always allowed (unlimited).
    - ``used + reserved + amount <= ceiling`` -> allowed; ``over_limit``
      once ``used >= limit`` (the ``SOFT`` grace band).
    - otherwise blocked.

    With the defaults this is ``used < ceiling``. A larger *amount* is for
    work whose size is known up front, like a test run: it is refused whole
    rather than allowed to start and end far past the ceiling. *reserved*
    is work already started but not yet recorded in ``usage`` (test runs
    still queued or running), so two runs can't each claim the same room.

    *serialize* takes :func:`_lock_quota` before reading, for a caller that
    creates the counted row in the same transaction. Skipped when unlimited.
    """
    policy = QuotaRegistry.get_policy(org)
    limit = policy.limits.get(resource)
    if serialize and limit is not None:
        _lock_quota(db, org_id, resource)
    used = _read_usage(db, org_id, resource)
    is_stock = resource in _STOCK_COUNTERS
    kind = STOCK_KIND if is_stock else FLOW_KIND
    # Stock resources never reset, so they carry no period end -- see QuotaVerdict.
    period_end = None if is_stock else _current_period()[1].isoformat()

    if limit is None:
        return QuotaVerdict(
            resource=resource,
            used=used,
            limit=None,
            allowed=True,
            over_limit=False,
            kind=kind,
            period_end=period_end,
            requested=amount,
        )

    ceiling = policy.ceiling_for(limit)
    return QuotaVerdict(
        resource=resource,
        used=used,
        limit=limit,
        allowed=used + reserved + amount <= ceiling,
        over_limit=used >= limit,
        kind=kind,
        period_end=period_end,
        requested=amount,
        remaining=max(ceiling - used - reserved, 0),
    )


def enforce_quota(
    db: Session,
    org_id: str,
    org: Optional[Organization],
    resource: QuotaResource,
    amount: int = 1,
    reserved: int = 0,
) -> QuotaVerdict:
    """Check *resource* for *org_id* and raise if blocked.

    The shared entry point for both enforcement paths -- see the module
    docstring. Returns the verdict when allowed, so a caller in the soft
    grace band (``verdict.over_limit``) can still act on it (a warning
    response header, say) without a second query.

    A stock resource is checked under :func:`_lock_quota`: its usage is a
    live count, and the row the caller is about to insert only counts once
    committed, so concurrent creates must not all read the same count. The
    caller has to insert on this same session before its next commit.

    :raises QuotaExceededError: if the verdict is not allowed.
    """
    serialize = resource in _STOCK_COUNTERS
    verdict = check_quota(db, org_id, org, resource, amount, reserved, serialize=serialize)
    if not verdict.allowed:
        raise QuotaExceededError(verdict)
    return verdict


@dataclass
class QuotaReservation:
    """Units of a flow resource claimed up front by :func:`reserve_quota`.

    *period_start* is ``None`` when nothing was reserved (the resource is
    unlimited), in which case :meth:`settle` accrues the consumed amount the
    usual way instead of giving back the remainder.
    """

    org_id: str
    resource: QuotaResource
    amount: int
    period_start: Optional[date]
    _settled: bool = field(default=False, init=False, repr=False)

    def to_wire(self) -> dict:
        """JSON-safe form, so a background job can settle what its route reserved."""
        return {
            "org_id": self.org_id,
            "resource": self.resource.value,
            "amount": self.amount,
            "period_start": self.period_start.isoformat() if self.period_start else None,
        }

    @classmethod
    def from_wire(cls, raw: dict) -> "QuotaReservation":
        period_start = raw.get("period_start")
        return cls(
            org_id=raw["org_id"],
            resource=QuotaResource(raw["resource"]),
            amount=int(raw["amount"]),
            period_start=date.fromisoformat(period_start) if period_start else None,
        )

    def settle(self, db: Session, consumed: int) -> None:
        """Record that *consumed* units were really used. Logs failures instead of raising.

        Only the first call counts, so a fallback path can settle unconditionally.
        *db* is the request session, used after the work on it is done; a
        release commits it.
        """
        if self._settled:
            return
        self._settled = True
        try:
            self._settle(db, max(consumed, 0))
        except Exception:
            logger.warning(
                "Failed to settle %s reservation of %s for org %s",
                self.resource.value,
                self.amount,
                self.org_id,
                exc_info=True,
            )

    def apply(self, db: Session, consumed: int) -> None:
        """Accrue the overrun or release the unused part, without committing *db*."""
        consumed = max(consumed, 0)
        if self.period_start is None:
            dispatch_accrual(self.org_id, self.resource, consumed)
        elif consumed > self.amount:
            dispatch_accrual(self.org_id, self.resource, consumed - self.amount)
        else:
            unused = self.amount - consumed
            release_usage(db, self.org_id, self.resource, unused, self.period_start)

    def _settle(self, db: Session, consumed: int) -> None:
        try:
            self.apply(db, consumed)
            db.commit()
        except Exception:
            # The work may have left the session in a failed transaction; retry on a clean one.
            db.rollback()
            self.apply(db, consumed)
            db.commit()


def reserve_quota(
    db: Session,
    org_id: str,
    org: Optional[Organization],
    resource: QuotaResource,
    amount: int,
) -> QuotaReservation:
    """Claim *amount* of a flow resource before doing the work, or raise.

    For work whose size is known up front: sync test generation, or a job
    launched with :func:`rhesis.backend.jobs.launch_reserved_job`. The check
    and the increment are one statement, so concurrent requests cannot all
    pass a check against the same total. Commits *db* so the usage row is not
    locked while the work runs; call with nothing else pending on it. Pass what was really used to
    :meth:`QuotaReservation.settle` afterwards.

    :raises QuotaExceededError: if *amount* does not fit under the ceiling.
    """
    policy = QuotaRegistry.get_policy(org)
    limit = policy.limits.get(resource)
    if limit is None:
        return QuotaReservation(org_id, resource, amount, None)

    ceiling = policy.ceiling_for(limit)
    period = _current_period()
    new_used = reserve_usage(db, org_id, resource, amount, ceiling, period)
    if new_used is None:
        used = _read_usage(db, org_id, resource)
        raise QuotaExceededError(
            QuotaVerdict(
                resource=resource,
                used=used,
                limit=limit,
                allowed=False,
                over_limit=used >= limit,
                kind=FLOW_KIND,
                period_end=period[1].isoformat(),
                requested=amount,
                remaining=max(ceiling - used, 0),
            )
        )
    db.commit()
    # Local import: usage_notifications pulls in the notification service graph.
    from rhesis.backend.app.services.usage_notifications import notify_flow_crossing

    notify_flow_crossing(db, org_id, resource, previous_used=new_used - amount, new_used=new_used)
    return QuotaReservation(org_id, resource, amount, period[0])


BACKSTOP_MULTIPLIER = 10


def check_backstop(
    db: Session,
    org_id: str,
    org: Optional[Organization],
    resource: QuotaResource,
) -> QuotaVerdict:
    """Like :func:`check_quota` but at ``BACKSTOP_MULTIPLIER`` x the tier limit.

    The backstop is a safety valve for runaway exporters, not normal quota
    enforcement. It uses the tier's published limit (not the overage ceiling)
    as the base, so a 10x backstop on a 1M-span Team tier fires at 10M, well
    clear of the 1.25M soft overage band.

    An unlimited tier (``limit is None``) is never backstopped.
    """
    policy = QuotaRegistry.get_policy(org)
    limit = policy.limits.get(resource)
    if limit is None:
        return QuotaVerdict(
            resource=resource,
            used=0,
            limit=None,
            allowed=True,
            over_limit=False,
            kind=FLOW_KIND,
            period_end=None,
        )

    used = _read_usage(db, org_id, resource)
    backstop_ceiling = limit * BACKSTOP_MULTIPLIER
    period_end = _current_period()[1].isoformat()

    return QuotaVerdict(
        resource=resource,
        used=used,
        limit=backstop_ceiling,
        allowed=used < backstop_ceiling,
        over_limit=used >= limit,
        kind=FLOW_KIND,
        period_end=period_end,
    )


__all__ = [
    "BACKSTOP_MULTIPLIER",
    "QuotaExceededError",
    "QuotaReservation",
    "QuotaVerdict",
    "check_backstop",
    "check_quota",
    "enforce_quota",
    "quota_exceeded_response_body",
    "reserve_quota",
]
