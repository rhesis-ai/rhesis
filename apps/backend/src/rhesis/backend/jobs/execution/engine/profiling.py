"""A run's CPU, peak memory (a process high-water mark) and context switches, logged once."""

import logging
import resource
import sys
from dataclasses import dataclass
from typing import Mapping

logger = logging.getLogger(__name__)

_RSS_DIVISOR = 1024 * 1024 if sys.platform == "darwin" else 1024


@dataclass
class ResourceSnapshot:
    """Point-in-time capture of process resource counters."""

    user_cpu_s: float
    system_cpu_s: float
    peak_rss_mb: float
    voluntary_ctx_switches: int
    involuntary_ctx_switches: int

    @classmethod
    def take(cls) -> "ResourceSnapshot":
        ru = resource.getrusage(resource.RUSAGE_SELF)
        return cls(
            user_cpu_s=ru.ru_utime,
            system_cpu_s=ru.ru_stime,
            peak_rss_mb=ru.ru_maxrss / _RSS_DIVISOR,
            voluntary_ctx_switches=ru.ru_nvcsw,
            involuntary_ctx_switches=ru.ru_nivcsw,
        )


def log_run_report(
    *,
    before: ResourceSnapshot,
    after: ResourceSnapshot,
    wall_time_ms: float,
    total_plays: int,
    counts: Mapping[str, int],
    concurrency: int,
    test_run_id: str = "",
) -> None:
    """Emit a structured profiling report via the standard logger."""
    failed, skipped = counts.get("failed", 0), counts.get("skipped", 0)
    # Apart from the successes: a run the endpoint rejected wholesale would otherwise be
    # logged as 100% ok.
    rejected = counts.get("endpoint_error", 0)
    cancelled = counts.get("cancelled", 0)
    succeeded = total_plays - failed - skipped - rejected - cancelled

    user = round(after.user_cpu_s - before.user_cpu_s, 2)
    sys_cpu = round(after.system_cpu_s - before.system_cpu_s, 2)
    total_cpu = round(user + sys_cpu, 2)
    rss_peak = round(after.peak_rss_mb)
    rss_growth = round(after.peak_rss_mb - before.peak_rss_mb)
    vol_cs = after.voluntary_ctx_switches - before.voluntary_ctx_switches
    invol_cs = after.involuntary_ctx_switches - before.involuntary_ctx_switches

    wall_s = round(wall_time_ms / 1000, 1)
    cpu_pct = round(total_cpu / (wall_s or 1) * 100, 1)

    logger.info(
        "[ENGINE] run=%s plays=%d (ok=%d fail=%d skip=%d rejected=%d cancelled=%d) "
        "concurrency=%d | "
        "wall=%ss | cpu: user=%ss sys=%ss total=%ss (%s%%) | "
        "mem: peak_rss=%sMB growth=%sMB | ctx_sw: vol=%d invol=%d",
        test_run_id,
        total_plays,
        succeeded,
        failed,
        skipped,
        rejected,
        cancelled,
        concurrency,
        wall_s,
        user,
        sys_cpu,
        total_cpu,
        cpu_pct,
        rss_peak,
        rss_growth,
        vol_cs,
        invol_cs,
    )
