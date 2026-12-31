"""What happens to a metric's code when it is saved: a review, and one run on an example."""

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import CODE_METRIC_CLASS, CODE_METRIC_CODE
from rhesis.backend.app.services.code_metric.review import REVIEW_KEY, CodeRefused, review_code
from rhesis.sdk.models.request_timeout import scoped_request_timeout

#: How long a save waits for a busy runner before it skips the run.
WAIT_SECONDS = 3.0


@dataclass
class CodeCheck:
    review: Optional[Dict[str, Any]] = None
    warnings: List[str] = field(default_factory=list)

    def keep_on(self, metric: Any) -> None:
        """Store the review in ``metric``'s config, once nothing replaces that any more."""
        if self.review:
            metric.config = {**metric.config, REVIEW_KEY: self.review}


def check_code_on_save(
    db: Session,
    metric: Any,
    organization_id: str,
    user_id: str,
    stored: Optional[Any] = None,
) -> CodeCheck:
    """Review the code ``metric`` is about to be saved with, and run it once if it is new.

    ``stored`` is the metric an update changes. Raises ``CodeRefused`` for code that looks like
    an attack or can never run. Takes up to a minute, so call it before locking a row. Any
    other metric gets an empty check.
    """
    was_code = getattr(stored, "class_name", None) == CODE_METRIC_CLASS
    if metric.class_name != CODE_METRIC_CLASS and (metric.class_name or not was_code):
        return CodeCheck()
    if metric.config is None and not was_code:
        # A metric turned into code runs what its config already held, so that is checked.
        metric.config = dict(getattr(stored, "config", None) or {})
    code = (metric.config or {}).get(CODE_METRIC_CODE)
    if not code:
        return CodeCheck()
    _refuse_unreadable(code)
    before = (stored.config or {}) if was_code else {}
    review = review_code(db, code, organization_id, user_id, metric, stored, before.get(REVIEW_KEY))
    is_new = code != before.get(CODE_METRIC_CODE)
    return CodeCheck(review, _first_run_warnings(code) if is_new else [])


def _refuse_unreadable(code: Any) -> None:
    """A judge's config may hold anything as ``code``, so check it before a model reads it."""
    if not isinstance(code, str):
        # Before the SDK import, so a core install turns bad code into a 422, not a 500.
        raise CodeRefused("Invalid config: code must be a string")
    try:
        from rhesis.sdk.metrics.providers.native.code_metric import check_code
    except ImportError:  # a core install, which runs no metric
        return
    try:
        check_code(code)
    except ValueError as e:
        raise CodeRefused(f"Invalid config: {e}") from e


def _first_run_warnings(code: str) -> List[str]:
    """What went wrong when ``code`` ran on the example. Only a warning, since real results may
    hold what the example lacks, except for a package the sandbox hasn't."""
    try:
        from rhesis.backend.app.services.code_metric.generate import PACKAGES
        from rhesis.backend.app.services.code_metric.preview import run_on_example
        from rhesis.backend.app.services.code_metric.runner import CodeRunnerError
    except ImportError:  # a core install, which runs no metric
        return []

    deadline = time.monotonic() + WAIT_SECONDS
    try:
        with scoped_request_timeout(
            lambda: WAIT_SECONDS, remaining_budget=lambda: deadline - time.monotonic()
        ):
            error = run_on_example(code).error
    except CodeRunnerError:
        return []
    if error is None:
        return []
    where = f"Line {error.line}: " if error.line else ""
    if error.type == "ModuleNotFoundError":
        raise CodeRefused(
            f"{where}{error.message}. The code can import the Python standard library and "
            f"{', '.join(PACKAGES)}."
        )
    said = ": ".join(part for part in (error.type, error.message) if part)
    return [f"The code failed on an example result. {where}{said}. Fix it before you use it."]
