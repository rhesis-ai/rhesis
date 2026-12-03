"""How a batch runs one test: its conversation with the endpoint, or a stored output."""

import asyncio
import copy
import logging
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.services.run_config import run_parameters
from rhesis.backend.jobs.execution.batch.context import ExecutionContext

if TYPE_CHECKING:
    from rhesis.backend.jobs.execution.executors.output_providers import ContractResolution

logger = logging.getLogger(__name__)


async def load_input_files_lazy(ctx: ExecutionContext, test_id: str) -> Optional[List]:
    """Load a test's input file references on demand, inside the semaphore."""
    if test_id in ctx.input_files:
        return ctx.input_files[test_id] or None
    if ctx.tests_with_files is not None and test_id not in ctx.tests_with_files:
        return None

    def _load():
        from rhesis.backend.app.database import get_db_with_tenant_variables
        from rhesis.backend.jobs.execution.executors.data import load_test_files

        with get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        ) as db:
            return load_test_files(db, test_id)

    try:
        files = await asyncio.to_thread(_load)
        ctx.input_files[test_id] = files
        if files:
            return files
    except Exception as e:
        logger.warning(f"[BATCH] Failed to load input files for {test_id}: {e}")
    return None


async def resolve_contract_lazy(ctx: ExecutionContext, test_id: str) -> "ContractResolution":
    """Resolve the evaluation contract for a batch multi-turn test.

    ``ctx.test_data``'s ``test`` object was loaded in a session that has since closed (see
    ``ExecutionContext``'s docstring), so it can't be mutated and persisted here. This opens
    its own short-lived session and re-queries the row fresh -- the same pattern
    ``load_input_files_lazy`` above uses -- then delegates to the same resolution and
    usability rule the live (non-batch) path uses, so the two cannot drift apart. See
    ``executors.output_providers.resolve_contract``.
    """
    from uuid import UUID

    from rhesis.backend.jobs.execution.executors.output_providers import ContractResolution

    def _resolve():
        from rhesis.backend.app.database import get_db_with_tenant_variables
        from rhesis.backend.app.utils.crud_utils import get_item_detail
        from rhesis.backend.app.utils.query_utils import include
        from rhesis.backend.jobs.execution.executors.output_providers import (
            resolve_contract,
        )

        with get_db_with_tenant_variables(
            ctx.organization_id, ctx.user_id or "", ctx.project_id or ""
        ) as db:
            test = get_item_detail(
                db,
                Test,
                UUID(test_id),
                ctx.organization_id,
                ctx.user_id,
                related_fields=(
                    include(Test.requirement),
                    include(Test.category),
                    include(Test.topic),
                ),
            )
            if test is None:
                return ContractResolution(None, False, "The test no longer exists.")
            return resolve_contract(
                db, test, ctx.user_id, ctx.evaluation_text_model or ctx.evaluation_model
            )

    try:
        return await asyncio.to_thread(_resolve)
    except Exception as e:
        logger.warning(f"[BATCH] Failed to resolve evaluation contract for {test_id}: {e}")
        return ContractResolution(None, False, f"Resolving its evaluation contract failed: {e}")


async def run_test(
    ctx: ExecutionContext,
    test: Test,
    test_id: str,
    test_execution_context: Dict[str, str],
    penelope_agent: Any = None,
) -> Dict[str, Any]:
    """Run a test against the run's endpoint, or replay a re-score's stored output."""
    if ctx.stored_outputs is not None:
        return _replay_stored_output(ctx, test_id)

    from rhesis.backend.jobs.execution.conversation import run_conversation
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

    target = BackendEndpointTarget(
        endpoint=ctx.endpoint,
        organization_id=ctx.organization_id,
        user_id=ctx.user_id,
        project_id=ctx.project_id,
        test_execution_context=test_execution_context,
        invoke_max_attempts=ctx.invoke_max_attempts,
        invoke_retry_min_wait=ctx.invoke_retry_min_wait,
        invoke_retry_max_wait=ctx.invoke_retry_max_wait,
        params=run_parameters(ctx.test_run),
        test_parameters=test.test_parameters,
    )
    conversation = await run_conversation(
        test,
        target,
        await load_input_files_lazy(ctx, test_id) or [],
        penelope_agent,
        lambda: resolve_contract_lazy(ctx, test_id),
    )
    return {
        "output": conversation.output,
        "penelope_metrics": conversation.penelope_metrics,
        "deferred_traces": target.deferred_traces,
        "scoreable": conversation.scoreable,
    }


def _replay_stored_output(ctx: ExecutionContext, test_id: str) -> Dict[str, Any]:
    """A re-score's output: the reference run's stored one, with no endpoint call."""
    stored = ctx.stored_outputs.get(test_id) if ctx.stored_outputs else None
    if stored is None:
        raise ValueError(f"No stored output for test {test_id} in run {ctx.reference_test_run_id}")
    # Copied: scoring may record a discard reason on it, and a recovery round must
    # replay the original.
    return {"output": copy.deepcopy(stored), "penelope_metrics": {}, "deferred_traces": []}
