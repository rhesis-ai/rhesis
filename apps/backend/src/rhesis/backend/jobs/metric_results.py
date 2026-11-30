"""Write metric_result rows for recent results that have none.

Beat queues ``reconcile_metric_results`` hourly (``beat_schedule`` in ``celery/config.py``).
It covers results stored while the migration ran by a pod still on the previous release, and
any job-path row write that failed (``metric_result.write_failed`` in the logs); see
``services.metric_results.reconcile_metric_results``.
"""

import logging

from rhesis.backend.app.database import engine
from rhesis.backend.app.services.metric_results import reconcile_metric_results as reconcile
from rhesis.backend.celery.core import app

logger = logging.getLogger(__name__)


@app.task(ignore_result=True)
def reconcile_metric_results() -> int:
    """Returns the rows written, for tests."""
    with engine.connect() as connection:
        written = reconcile(connection)
    if written:
        logger.warning("Reconciled %d metric_result rows that were missing", written)
    return written
