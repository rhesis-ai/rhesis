"""Process-wide sink that accrues MODEL_TOKENS for every LLM call.

Registered once at startup (see :func:`install_usage_sink`, called from the
FastAPI lifespan and from Celery worker init). From then on every model the
SDK builds -- anywhere in the process, through any code path, whether or not
that code has heard of usage accounting -- reports its token usage here.

This replaces a per-instance ``on_usage`` closure that each model
construction site had to remember to pass. That design put the same bug in
N places: three construction sites had silently skipped accrual, and the
only reason we knew is that someone went looking at the dashboard. A sink
cannot be forgotten because there is nothing to remember.

Two inputs decide what happens to an emission:

**Whether to skip** -- ``UsageReporting.usage_metered``, stamped by the
model-resolution layer. When ``USAGE_QUOTAS_ENABLED`` is true (Rhesis
cloud), a ``metered=False`` model is skipped: the org supplied its own API
key and pays the provider directly. When quotas are off (self-hosted), every
model accrues regardless of ``usage_metered`` so the usage page shows total
instance spend. ``None`` (unstamped) always warns via :func:`_warn_unstamped`
-- it is a construction-boundary defect in either deployment mode.

**Who to bill** -- the ambient organization from
:mod:`rhesis.backend.app.usage_attribution`, read at emission time rather
than captured at construction time. When nothing is bound the tokens are
real but unattributable, which is a defect in the binding, not a reason to
drop them on the floor -- so they are counted as unattributed rather than
silently discarded (:func:`_record_unattributed`).
"""

from __future__ import annotations

import logging
import math
from fractions import Fraction
from typing import Optional, Set, Tuple

from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.quota.hosted_spend import hosted_spend
from rhesis.backend.app.services import usage_coalescer
from rhesis.backend.app.usage_attribution import current_usage_org, current_usage_run
from rhesis.sdk.models.base import (
    CallSettle,
    ModelCallRequest,
    TokenUsage,
    UsageReporting,
    set_default_precall_check,
    set_default_usage_callback,
)
from rhesis.sdk.models.providers.litellm import LiteLLM

logger = logging.getLogger(__name__)

#: Log marker for usage that arrived with no organization bound. Stable and
#: greppable on purpose -- alert on a nonzero rate of this.
UNATTRIBUTED_MARKER = "usage.unattributed"

#: Log marker for a model built outside the resolution layer, so nobody
#: recorded whose credentials pay for it. One per (provider, model) so a hot
#: loop does not drown the log.
UNSTAMPED_MARKER = "usage.unstamped_model"

#: Deliberately unsynchronised. The sink runs concurrently (async requests,
#: threadpool metric judges, the Celery threads pool), so two callers can
#: race between the membership test and the add. That is fine: ``set.add`` on
#: an already-hashed tuple is atomic under the GIL, so the race cannot corrupt
#: the set or raise -- it can only produce a duplicate log line. Dedup here is
#: best-effort noise control, not correctness, and a lock on the logging path
#: would cost more than the occasional repeated warning.
_warned_unstamped: Set[Tuple[str, str]] = set()

#: Where quotas are enforced, a token read from a prompt cache counts as this fraction
#: of a token toward MODEL_TOKENS. Gemini and Anthropic bill cache reads at about a
#: tenth of the input price, so the saving reaches the org. The usage page states it
#: (``QUOTA_RESOURCE_NOTES`` in apps/frontend/src/constants/quota.ts).
CACHE_READ_WEIGHT = Fraction(1, 10)


def quota_tokens(usage: TokenUsage) -> int:
    """The tokens one call counts toward MODEL_TOKENS: cache reads count at a discount.

    ``total_tokens`` includes cache reads for every provider, so only that share is
    taken off; everything else, reasoning tokens included, counts as before.
    """
    cache_read = usage.get("cache_read_tokens", 0)
    # Exact, and rounded up: a call never counts for less than its weighted reads.
    weighted_reads = math.ceil(cache_read * CACHE_READ_WEIGHT)
    return max(0, usage["total_tokens"] - cache_read + weighted_reads)


def _model_identity(model: UsageReporting) -> Tuple[str, str]:
    return (
        getattr(model, "PROVIDER", "") or model.__class__.__name__,
        getattr(model, "model_name", "") or "",
    )


def _warn_unstamped(model: UsageReporting) -> None:
    """Flag a model nobody recorded provenance for, once per provider/model.

    Names the provider and model only. Never the key, and never anything
    derived from it.
    """
    identity = _model_identity(model)
    if identity in _warned_unstamped:
        return
    _warned_unstamped.add(identity)
    provider, model_name = identity
    logger.warning(
        "%s: %s/%s was built outside the model-resolution layer, so nobody "
        "recorded whose credentials pay for it; billing it to the org. Route "
        "the call site through rhesis.backend.app.utils.user_model_utils.",
        UNSTAMPED_MARKER,
        provider,
        model_name,
        extra={"usage_marker": UNSTAMPED_MARKER, "provider": provider, "model": model_name},
    )


def _record_unattributed(usage: TokenUsage, model: UsageReporting) -> None:
    """Count billable usage that arrived with no organization bound.

    Deliberately not written to the ``usage`` table: it has a FK to
    ``organization.id`` and an RLS policy whose ``USING`` doubles as the
    insert check, so there is no row shape for "no org", and inventing a
    sentinel org would corrupt the table everyone bills from. A log line
    with structured fields is queryable (``JsonLogFormatter`` forwards
    ``usage_marker`` and friends) without putting fiction in the ledger.
    """
    provider, model_name = _model_identity(model)
    logger.warning(
        "%s: %s tokens from %s/%s with no organization bound; not accrued. "
        "The call path did not bind usage attribution -- see "
        "rhesis.backend.app.usage_attribution.",
        UNATTRIBUTED_MARKER,
        usage["total_tokens"],
        provider,
        model_name,
        extra={
            "usage_marker": UNATTRIBUTED_MARKER,
            "provider": provider,
            "model": model_name,
            "total_tokens": usage["total_tokens"],
        },
    )


def priced_model_name(model: UsageReporting) -> str:
    """``provider/model``, the form litellm's price list knows."""
    provider, model_name = _model_identity(model)
    if "/" in model_name or not provider:
        return model_name
    return f"{provider.lower()}/{model_name}"


#: What users of a hosted deployment see for the platform's own model.
PLATFORM_MODEL_NAME = "Rhesis"


def shown_platform_model(name: str) -> str:
    """``name``, the platform's own model, as users may see it. It is named only on a
    self-hosted deployment, where the user runs the platform."""
    return name if get_application_settings().is_local else PLATFORM_MODEL_NAME


def shown_name(model: UsageReporting, name: str) -> str:
    """``name`` of a built *model* as users may see it: an organization's own keeps it."""
    return name if model.usage_metered is False else shown_platform_model(name)


def _tally_run_usage(usage: TokenUsage, model: UsageReporting) -> None:
    if current_usage_run() is None:
        return
    from rhesis.backend.app.services.dev_run.run_usage import record_run_usage

    name = priced_model_name(model)
    record_run_usage(
        name, usage["input_tokens"], usage["output_tokens"], shown_as=shown_name(model, name)
    )


def accrue_model_tokens(usage: TokenUsage, model: UsageReporting) -> None:
    """Accrue one model call's tokens against the ambient organization.

    The SDK hands us an already-normalized :class:`TokenUsage`, so there is
    no provider dialect to parse here. :mod:`usage_coalescer` sums it and queues the
    write on a worker and never raises, which matters most on this path:
    unlike the Celery call sites, this runs during interactive requests a
    user is waiting on.
    """
    if model.usage_metered is None:
        _warn_unstamped(model)
    # Before the metering skip: a run's Rhesis-side cost counts whoever pays the provider.
    _tally_run_usage(usage, model)
    quotas_enabled = get_application_settings().usage_quotas_enabled
    if quotas_enabled and model.usage_metered is False:
        return

    organization_id = current_usage_org()
    if not organization_id:
        _record_unattributed(usage, model)
        return

    # Without quotas the count is only a record of what the instance used, so it stays
    # comparable with the provider's bill.
    tokens = quota_tokens(usage) if quotas_enabled else usage["total_tokens"]
    usage_coalescer.add(organization_id, QuotaResource.MODEL_TOKENS, tokens)


def _counts_toward_hosted_cap(model: UsageReporting) -> bool:
    """A LiteLLM model that may be on our credentials: what the hosted spend caps cover.

    Unstamped models count: nobody recorded whose key they use, so fail closed.
    LiteLLM only, so the in-cluster RhesisLLM loopback (worker -> backend ->
    Vertex) counts once, on the backend's own LiteLLM call.
    """
    return model.usage_metered is not False and isinstance(model, LiteLLM)


def check_hosted_spend(
    model: UsageReporting,
    request: Optional[ModelCallRequest] = None,
    organization_id: Optional[str] = None,
) -> Optional[CallSettle]:
    """Refuse a hosted call a spend limit forbids; charge it when it will run.

    Installed as the SDK's pre-call check, which passes *request* and settles the
    charge when the call ends. Called without one when a model is resolved, to
    refuse a run before it is queued.
    """
    if not _counts_toward_hosted_cap(model):
        return None
    org_id = organization_id or current_usage_org()
    if request is None:
        hosted_spend.check_capacity(org_id)
        return None
    return hosted_spend.admit(model.model_name, request, org_id)


def install_usage_sink() -> None:
    """Register :func:`accrue_model_tokens` as the SDK's process-wide sink.

    Idempotent, and safe to call from both the API lifespan and Celery
    worker init -- a process only ever runs one of them, but tests exercise
    both.
    """
    set_default_usage_callback(accrue_model_tokens)
    set_default_precall_check(check_hosted_spend)
    hosted_spend.start()


def uninstall_usage_sink() -> None:
    """Remove the sink. For tests that need a process with no accounting."""
    set_default_usage_callback(None)
    set_default_precall_check(None)
    _warned_unstamped.clear()


def stamp_usage_provenance(model: object, metered: Optional[bool]) -> object:
    """Record on *model* whether we pay for its tokens, and return it.

    Called by the model-resolution layer at the point it knows where the API
    key came from. Tolerates a non-model (the resolution chain can still
    hand back a bare provider string on construction failure) so callers do
    not each need an isinstance check.
    """
    if isinstance(model, UsageReporting):
        model.usage_metered = metered
    return model
