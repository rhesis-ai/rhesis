"""One log line per generation request, for counting requests and tokens."""

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterator, Mapping

logger = logging.getLogger("rhesis-polyphemus")


class UsageStatus(str, Enum):
    OK = "ok"
    ERROR = "error"


@dataclass
class RequestUsage:
    """What one request used. ``items`` is 1, or the batch size."""

    items: int = 1
    failed_items: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, result: Mapping[str, Any]) -> None:
        """Count one model response, or one failed batch item."""
        if "error" in result:
            self.failed_items += 1
            return
        self.input_tokens += result["usage"]["prompt_tokens"]
        self.output_tokens += result["usage"]["completion_tokens"]


@contextmanager
def log_usage(endpoint: str, user_id: object, items: int = 1) -> Iterator[RequestUsage]:
    """Log what a request used when it ends, also when it fails.

    The Polyphemus dashboard in Grafana reads these fields, so rename them in both places.
    """
    usage = RequestUsage(items=items)
    status = UsageStatus.ERROR
    start = time.perf_counter()
    try:
        yield usage
        status = UsageStatus.OK
    finally:
        if status is UsageStatus.ERROR:
            usage.failed_items = items
        logger.info(
            "usage endpoint=%s user_id=%s status=%s items=%d failed_items=%d "
            "input_tokens=%d output_tokens=%d duration_ms=%d",
            endpoint,
            user_id,
            status.value,
            usage.items,
            usage.failed_items,
            usage.input_tokens,
            usage.output_tokens,
            (time.perf_counter() - start) * 1000,
        )
