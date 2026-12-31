"""Client for the code runner, the only place a metric's code is ever executed.

The backend and worker send it the code and one unit of data, and check what comes back: the
runner holds a stranger's code, so its answer is no more trusted than the code is.
"""

import json
import logging
import math
import random
import threading
import time
from collections import defaultdict
from functools import partial
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import httpx

from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.services.audit_events import record_code_crash
from rhesis.backend.app.usage_attribution import current_usage_org
from rhesis.backend.app.utils.crud_utils import clean_strings_recursive
from rhesis.sdk.metrics.providers.native.code_metric import CodeMetric
from rhesis.sdk.models.request_timeout import resolve_remaining_budget

logger = logging.getLogger(__name__)

#: The runner's own limit, checked here so the reason is clear.
MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_REASON_CHARS = 4_000
MAX_DETAILS_CHARS = 16_000
#: Far below what JSON encoding can take, or a stored result could not be read back.
MAX_DETAILS_DEPTH = 20
#: Longer than one unit can take in the runner: 7 s queued, 5 s running, 2 s to stop it.
REQUEST_TIMEOUT_SECONDS = 20.0
#: How long to keep asking a busy or restarting runner.
WAIT_FOR_RUNNER_SECONDS = 60.0
_RETRY_PAUSE_SECONDS = (0.2, 1.0)
#: How long to wait behind the organization's own code, when the caller sets no limit.
WAIT_FOR_SLOT_SECONDS = 300.0
#: Units one organization runs at once from one process, so a big run leaves room for others.
MAX_UNITS_PER_ORG = 2
#: A wait this long that ends without an answer means the runner is down, not busy.
DOWN_AFTER_SECONDS = 10.0
#: How long calls then fail at once, so a run doesn't wait on every unit. One call, the probe,
#: still reaches the runner after that, and its answer says whether the runner is back.
DOWN_SECONDS = 30.0

NOT_CONFIGURED = "Code runner not configured on this install"
NOT_RESPONDING = "The code runner isn't responding"
BUSY = "The code runner is busy"
#: The runner shares its slots fairly between the organizations named here.
OWNER_HEADER = "X-Rhesis-Organization"
NO_SLOT = "Too much of your organization's metric code is running at once"
NO_TIME = "There was no time left to run the code"

_lock = threading.Lock()
_org_slots: Dict[Optional[str], threading.BoundedSemaphore] = defaultdict(
    lambda: threading.BoundedSemaphore(MAX_UNITS_PER_ORG)
)


class CodeRunnerError(RuntimeError):
    """The code could not be run. Not a fault of the code, and already retried."""


class UnitTooLarge(CodeRunnerError):
    """This unit doesn't fit in a request. Others may."""


class _Busy(Exception):
    """The runner has no free slot, or is restarting."""

    def __init__(self, answered: bool = False) -> None:
        super().__init__()
        #: Said so itself: it is up.
        self.answered = answered


class _Down(CodeRunnerError):
    """The runner gave no answer for a whole wait."""


class _Health:
    """Whether calls in this process should reach the runner now."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._down_until = 0.0
        self._probing = False

    def check(self) -> None:
        """Raise at once while the runner is known to be down."""
        with self._lock:
            if self._down_until and (time.monotonic() < self._down_until or self._probing):
                raise CodeRunnerError(NOT_RESPONDING)

    def claim(self) -> bool:
        """Like ``check``; True when this call is the probe after a down period."""
        with self._lock:
            if not self._down_until:
                return False
            if time.monotonic() < self._down_until or self._probing:
                raise CodeRunnerError(NOT_RESPONDING)
            self._probing = True
            return True

    def answered(self, probe: bool) -> None:
        if probe:
            with self._lock:
                self._down_until, self._probing = 0.0, False

    def down(self, probe: bool) -> None:
        with self._lock:
            self._down_until = time.monotonic() + DOWN_SECONDS
            if probe:
                self._probing = False


_health = _Health()


def attach_runner(metric: Any) -> Any:
    """Give a code metric the runner; any other metric is returned as it is."""
    if isinstance(metric, CodeMetric):
        metric.run_code = partial(run_code, metric_id=metric.id)
    return metric


def run_code(code: str, unit: Dict[str, Any], metric_id: Optional[str] = None) -> Dict[str, Any]:
    """Run ``code`` on one unit in the code runner and return its result.

    Raises:
        CodeRunnerError: there is no runner, it doesn't answer, or the unit is too large.
    """
    url = get_application_settings().code_runner_url
    if not url:
        raise CodeRunnerError(NOT_CONFIGURED)
    body = json.dumps({"code": code, "units": [unit]}).encode()
    if len(body) > MAX_BODY_BYTES:
        raise UnitTooLarge(
            f"This trace is too large for a code metric: {len(body) / 1024 / 1024:.1f} MB, and "
            f"at most {MAX_BODY_BYTES // 1024 // 1024} MB fit"
        )
    organization_id = current_usage_org()
    with _lock:
        slot = _org_slots[organization_id]
    # Waiting behind the organization's own code says nothing about the runner.
    budget = resolve_remaining_budget()
    if budget is not None and budget <= 0:
        raise CodeRunnerError(NO_TIME)
    _health.check()
    if not slot.acquire(timeout=WAIT_FOR_SLOT_SECONDS if budget is None else budget):
        raise CodeRunnerError(NO_SLOT)
    try:
        result = _checked(_post_watched(url, body))
    finally:
        slot.release()
    if result["status"] == "crashed":
        _report_crash(organization_id, metric_id)
    return result


def _post_watched(url: str, body: bytes) -> Any:
    """``_post_until``, noting in ``_health`` whether the runner answered."""
    probe = _health.claim()
    try:
        answer = _post_until(url, body, time.monotonic() + _time_left())
    except CodeRunnerError as e:
        # A refusal is an answer. A probe that got none keeps the runner marked down.
        if isinstance(e, _Down) or (probe and str(e) == NOT_RESPONDING):
            _health.down(probe)
        else:
            _health.answered(probe)
        raise
    except BaseException:
        if probe:
            _health.down(probe)
        raise
    _health.answered(probe)
    return answer


def _time_left() -> float:
    budget = resolve_remaining_budget()
    return WAIT_FOR_RUNNER_SECONDS if budget is None else min(budget, WAIT_FOR_RUNNER_SECONDS)


def _post_until(url: str, body: bytes, deadline: float) -> Any:
    started, answered = time.monotonic(), False
    while True:
        try:
            return _post(url, body)
        except _Busy as busy:
            answered = answered or busy.answered
            pause = random.uniform(*_RETRY_PAUSE_SECONDS)
            if time.monotonic() + pause >= deadline:
                # Busy is an answer: other organizations' calls keep going to it.
                if answered:
                    raise CodeRunnerError(BUSY) from None
                # A short wait, such as a save's, says the runner is restarting, not down.
                waited = time.monotonic() - started
                error = _Down if waited >= DOWN_AFTER_SECONDS else CodeRunnerError
                raise error(NOT_RESPONDING) from None
            time.sleep(pause)


def _post(url: str, body: bytes) -> Any:
    parsed = urlparse(url)
    # A socket in docker-compose, where the runner has no network at all.
    socket_path = parsed.path if parsed.scheme == "unix" else None
    base_url = "http://code-runner" if socket_path else url.rstrip("/")
    transport = httpx.HTTPTransport(uds=socket_path)
    try:
        with (
            httpx.Client(
                transport=transport, timeout=REQUEST_TIMEOUT_SECONDS, trust_env=False
            ) as client,
            client.stream(
                "POST",
                f"{base_url}/run",
                content=body,
                headers={
                    "Content-Type": "application/json",
                    OWNER_HEADER: str(current_usage_org() or ""),
                },
            ) as response,
        ):
            if response.status_code == 503:
                raise _Busy(answered=True)
            payload = _read(response)
    except httpx.TimeoutException as e:
        # Longer than any unit can take there, so the runner is stuck.
        raise _Down(NOT_RESPONDING) from e
    except httpx.TransportError as e:
        raise _Busy from e
    if response.status_code != 200:
        logger.error("Code runner answered %d", response.status_code)
        raise CodeRunnerError("The code runner refused the request")
    try:
        return json.loads(payload)
    except ValueError as e:
        raise CodeRunnerError("The code runner's answer can't be read") from e


def _read(response: httpx.Response) -> bytes:
    payload = b""
    for chunk in response.iter_bytes():
        payload += chunk
        if len(payload) > MAX_RESPONSE_BYTES:
            raise CodeRunnerError("The code runner's answer is too large")
    return payload


def _checked(answer: Any) -> Dict[str, Any]:
    """The one result in ``answer``, holding only what a result may, cut to size."""
    try:
        [result] = answer["results"]
        status = result["status"]
        error = result.get("error") or {}
        line = error.get("line")
        took = result.get("duration_ms")
        return {
            "status": str(status),
            "score": result.get("score"),
            "reason": _text(result.get("reason")),
            "details": _details(result.get("details")),
            "stdout": _text(result.get("stdout")) or "",
            "error": {
                "type": _text(error.get("type")),
                "message": _text(error.get("message")),
                "line": line if isinstance(line, int) else None,
            }
            if status != "ok"
            else None,
            "duration_ms": took if isinstance(took, (int, float)) and math.isfinite(took) else None,
        }
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as e:
        raise CodeRunnerError("The code runner's answer can't be read") from e


def _details(value: Any) -> Optional[Dict[str, Any]]:
    """``value`` if it can be stored, else None: a dict, not too long or too deep, with no NaN or
    infinity."""
    if not isinstance(value, dict) or _deeper_than(value, MAX_DETAILS_DEPTH):
        return None
    details = clean_strings_recursive(value)
    try:
        return details if len(json.dumps(details, allow_nan=False)) <= MAX_DETAILS_CHARS else None
    except ValueError:
        return None


def _deeper_than(value: Any, levels: int) -> bool:
    if not isinstance(value, (dict, list)):
        return False
    inside = value.values() if isinstance(value, dict) else value
    return levels == 0 or any(_deeper_than(item, levels - 1) for item in inside)


def _text(value: Any) -> Optional[str]:
    return None if value is None else clean_strings_recursive(str(value))[:MAX_REASON_CHARS]


def _report_crash(organization_id: Optional[str], metric_id: Optional[str]) -> None:
    """Code that broke the sandbox is worth a look: say whose it was, never what it was."""
    logger.warning("Metric code crashed: organization=%s metric=%s", organization_id, metric_id)
    record_code_crash(organization_id, metric_id)
