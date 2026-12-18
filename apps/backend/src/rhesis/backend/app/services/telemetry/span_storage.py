"""Store spans and their trace's enrichment in one transaction.

Both span-storing paths use this: queued ingest (SDK and OTLP routes) and the
endpoint invoker during test runs. The trace's stored spans are read once (that read
also serves the duplicate check), enrichment is computed in memory over stored + new
spans, and the result is stored once, on the trace's usage row. Ingest holds the trace's
advisory lock for the transaction, so concurrent batches of one trace enrich in turn
instead of racing.
"""

import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import List

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.telemetry import (
    create_trace_spans,
    load_trace_spans,
    lock_traces_for_ingest,
)
from rhesis.backend.app.crud.trace_usage import store_trace_enrichment
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.telemetry.enrichment.processor import calculate_enrichment

logger = logging.getLogger(__name__)


def store_spans(
    db: Session, spans: List[OTELSpanCreate], organization_id: str, commit: bool = True
) -> List[models.Trace]:
    """Insert the new spans of *spans*, enriched, and commit unless ``commit`` is False.
    Returns the new rows.

    Holds the traces' ingest lock until the commit, so batches of one trace (from
    ingest workers or the endpoint invoker) are stored and enriched one at a time,
    each seeing the spans the previous one stored.
    """
    trace_ids = {span.trace_id for span in spans}
    lock_traces_for_ingest(db, organization_id, trace_ids)
    existing = load_trace_spans(db, trace_ids)

    def enrich(new_rows: List[models.Trace]) -> None:
        enrich_traces(db, existing, new_rows)

    return create_trace_spans(
        db, spans, organization_id, existing=existing, before_commit=enrich, commit=commit
    )


def enrich_traces(db: Session, existing: List[models.Trace], new_rows: List[models.Trace]) -> None:
    """Compute each trace's enrichment over its stored and new spans and store it.

    Stored once per trace, on its usage row, so a new batch never rewrites the spans
    already stored. A failure leaves the trace unenriched (no cost shown) rather than
    losing the spans.
    """
    stored_by_trace = defaultdict(list)
    for row in existing:
        stored_by_trace[row.trace_id].append(row)
    new_by_trace = defaultdict(list)
    for row in new_rows:
        new_by_trace[row.trace_id].append(row)

    now = datetime.now(timezone.utc)
    enrichments = []
    for trace_id, new_spans in new_by_trace.items():
        stored = stored_by_trace.get(trace_id, [])
        try:
            spans = sorted([*stored, *new_spans], key=_start_utc)
            enriched = calculate_enrichment(spans).model_dump(mode="json", exclude_none=True)
        except Exception:
            logger.warning(f"Enrichment failed for trace {trace_id}", exc_info=True)
            continue
        # Stored spans are stamped only when an earlier batch's enrichment failed.
        for row in spans:
            if row.processed_at is None:
                row.processed_at = now
        test_run_id = next((span.test_run_id for span in spans if span.test_run_id), None)
        enrichments.append((trace_id, spans[0].project_id, test_run_id, enriched))
    if enrichments:
        # In the insert's transaction: a commit here would release the ingest lock.
        store_trace_enrichment(db, new_rows[0].organization_id, enrichments)


def _start_utc(span: models.Trace) -> datetime:
    # Stored rows come back timezone-aware; a new row keeps what the client sent, which
    # may be naive (taken as UTC, as Postgres stores it).
    start = span.start_time
    return start if start.tzinfo else start.replace(tzinfo=timezone.utc)
