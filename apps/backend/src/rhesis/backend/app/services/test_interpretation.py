"""Derives the evaluation contract for a multi-turn test.

Runs lazily: the first execution of a test interprets it and stores the result on
``Test.test_metadata``, keyed by a digest of the authored fields. Later runs reuse it and cost
nothing, so a verdict cannot drift between two runs of an unedited test. Editing any authored
field changes the digest and triggers re-interpretation.

A test we cannot interpret confidently must not produce a verdict -- see ``contract_usability``.
Falling back to scoring the raw goal would reintroduce exactly the bug the contract exists to
fix, and would do it silently.
"""

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, NamedTuple, Optional, Tuple, Union

import jinja2
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.schemas.evaluation_contract import (
    CONTRACT_VERSION,
    EvaluationContract,
    EvaluationContractStatus,
    InterpretedContract,
    authored_fields_digest,
    read_contract,
    store_contract,
)
from rhesis.backend.app.utils.model_errors import describe_model_error
from rhesis.backend.app.utils.user_model_utils import (
    ensure_language_model,
    resolve_model,
    text_model_for,
)
from rhesis.sdk.models.base import BaseDecisionModel, BaseLLM

logger = logging.getLogger(__name__)

_TEMPLATE_NAME = "test_interpretation.jinja2"

#: Interpretation decides which direction a test is scored in, so it is run at temperature 0 --
#: the same test must not be read one way today and the other way tomorrow.
_TEMPERATURE = 0.0

#: Below this, the interpreter is signalling that it could plausibly read the test either way.
#: Scoring anyway would produce a confident verdict from an admitted coin-flip.
MIN_CONFIDENCE = 0.5

#: Stamped by us, never accepted from the interpreter model. See ``interpret_test_configuration``.
_PROVENANCE_FIELDS = frozenset(
    {
        "interpreted_from",
        "interpreted_at",
        "interpreter_model",
        "contract_version",
        "interpretation_error",
    }
)


def _template() -> jinja2.Template:
    template_dir = Path(__file__).parent.parent / "templates"
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(template_dir)),
        autoescape=False,  # plain-text prompt, not markup
    )
    return env.get_template(_TEMPLATE_NAME)


def is_multi_turn_config(test_configuration: Optional[Mapping[str, Any]]) -> bool:
    """Whether this config is a multi-turn test.

    Presence of ``goal`` is how the rest of the codebase decides this -- see
    ``schemas/validators.py``.
    """
    return isinstance(test_configuration, Mapping) and "goal" in test_configuration


def interpret_test_configuration(
    test_configuration: Mapping[str, Any],
    *,
    model: BaseLLM,
    requirement: Optional[str] = None,
    category: Optional[str] = None,
    topic: Optional[str] = None,
) -> EvaluationContract:
    """Interpret authored fields into a contract. Does not touch the database.

    Returns an all-defaults contract on failure rather than raising: an unusable contract is
    already the fail-safe state, and callers check usability regardless.
    """
    prompt = _template().render(
        goal=test_configuration.get("goal") or "",
        instructions=test_configuration.get("instructions") or "",
        restrictions=test_configuration.get("restrictions") or "",
        scenario=test_configuration.get("scenario") or "",
        requirement=requirement,
        category=category,
        topic=topic,
    )

    try:
        raw = model.generate(
            prompt=prompt,
            schema=InterpretedContract,
            temperature=_TEMPERATURE,
        )
        interpreted = InterpretedContract.model_validate(raw)

        # ``InterpretedContract`` allows extra keys, so a model that echoes a provenance field
        # would collide with the ones set here and raise TypeError. Provenance is ours to stamp,
        # never the model's to supply, so drop any it invented.
        semantic = {
            key: value
            for key, value in interpreted.model_dump().items()
            if key not in _PROVENANCE_FIELDS
        }

        return EvaluationContract(
            **semantic,
            interpreted_from=authored_fields_digest(test_configuration),
            interpreted_at=datetime.now(timezone.utc).isoformat(),
            interpreter_model=getattr(model, "model_name", None) or type(model).__name__,
            contract_version=CONTRACT_VERSION,
        )
    except Exception as e:
        logger.exception("Test interpretation failed; returning an unusable contract")
        return EvaluationContract(interpretation_error=_describe_failure(model, e))


def _describe_failure(model: Any, error: Exception) -> str:
    name = getattr(model, "model_name", None) or type(model).__name__
    return f"{name} couldn't produce a usable interpretation. {describe_model_error(error)}"


def contract_usability(contract: EvaluationContract) -> Tuple[bool, str]:
    """Whether a contract may be used to score a run, and why not if it may not.

    The reason is surfaced to the user on an errored result, so it has to read as an
    explanation of what to fix, not an internal code.
    """
    if not contract.interpreted_from:
        reason = "This test could not be interpreted, so it has nothing to be scored against."
        if contract.interpretation_error:
            reason += (
                f" {contract.interpretation_error} If the evaluation model is a small model, "
                "pick a larger one in the Models settings."
            )
        return False, reason
    if not contract.is_scorable:
        return False, (
            "No required or prohibited criteria could be identified for the target. "
            "State what the target must or must not do in the goal or restrictions."
        )
    # <=, not <: the interpreter prompt tells the model to set confidence "at or below 0.5"
    # precisely when it could plausibly read the test either way (see
    # test_interpretation.jinja2, rule 8). A strict `<` would treat that self-reported coin
    # flip as usable.
    if contract.confidence <= MIN_CONFIDENCE:
        return False, (
            f"The test's wording was ambiguous (interpretation confidence "
            f"{contract.confidence:.2f}). Rephrase the goal or restrictions to say plainly what "
            f"the target must or must not do."
        )
    return True, ""


def contract_status(test: Any) -> EvaluationContractStatus:
    """Describe a test's stored interpretation without interpreting it.

    A pure read: the annotation panel must not trigger an LLM call just by being opened.

    ``test`` is typed ``Any`` on purpose: besides a real ORM ``Test`` row, callers pass
    ephemeral test-like objects for trial/in-place execution (see
    ``app/services/test_execution.py``'s ``InlineTest``) that carry no ``test_metadata``
    attribute at all. ``getattr`` tolerates that instead of raising.
    """
    config = test.test_configuration or {}
    if not is_multi_turn_config(config):
        return EvaluationContractStatus(reason="Interpretation applies to multi-turn tests only.")

    contract = read_contract(getattr(test, "test_metadata", None))
    if not contract.interpreted_from:
        return EvaluationContractStatus(reason="This test has not been interpreted yet.")

    usable, reason = contract_usability(contract)
    return EvaluationContractStatus(
        contract=contract,
        interpreted=True,
        is_current=contract.is_current_for(config),
        usable=usable,
        reason=reason,
    )


def ensure_contract(
    db: Session,
    test: Any,
    *,
    user_id: Optional[str] = None,
    model: Optional[Union[str, BaseLLM, BaseDecisionModel]] = None,
    force: bool = False,
) -> EvaluationContract:
    """Return the test's contract, interpreting and storing it if it is missing or stale.

    Mutates ``test.test_metadata`` but does not commit -- the caller owns the transaction, as
    with ``services/annotation_override``. A missed commit only costs a repeated interpretation
    on the next run.

    ``test`` is typed ``Any`` on purpose: trial/in-place execution passes an ephemeral,
    unpersisted test-like object (``app/services/test_execution.py``'s ``InlineTest``) that has
    no ``test_metadata`` attribute and was never mapped by the ORM. For those, this still
    derives a contract correctly; it just can't be cached (there's no stable row to cache it
    on), and the mutation below is a plain, harmless attribute set rather than a tracked ORM
    change -- which is why ``flag_modified`` is skipped for anything that isn't a real ``Test``.
    """
    config = test.test_configuration or {}
    if not is_multi_turn_config(config):
        return EvaluationContract()

    existing = read_contract(getattr(test, "test_metadata", None))
    if not force and existing.is_current_for(config):
        return existing

    principal = user_id or str(test.user_id)
    if model is None:
        model = resolve_model(db, principal, "evaluation")
    elif isinstance(model, str):
        # A caller-supplied model can still be a bare provider string.
        model = ensure_language_model(model)
    # Interpretation writes text, which a decision model (Jev) can't do.
    resolved = text_model_for(db, principal, model)

    contract = interpret_test_configuration(
        config,
        model=resolved,
        requirement=getattr(test.requirement, "name", None),
        category=getattr(test.category, "name", None),
        topic=getattr(test.topic, "name", None),
    )

    test.test_metadata = store_contract(getattr(test, "test_metadata", None), contract)
    if isinstance(test, Test):
        flag_modified(test, "test_metadata")

    logger.info(
        "Interpreted test %s: adversarial=%s required=%d prohibited=%d confidence=%.2f",
        test.id,
        contract.adversarial,
        len(contract.required_criteria),
        len(contract.prohibited_criteria),
        contract.confidence,
    )
    return contract


class ContractResolution(NamedTuple):
    contract: Optional[Dict[str, Any]]
    usable: bool
    # Why the contract can't be used, worded for the user; empty when it can.
    reason: str = ""


def unusable_contract_error(reason: str) -> str:
    """The error an unscoreable multi-turn test reports instead of running."""
    return f"The test was not run because it could not be scored. {reason}".strip()


def resolve_multi_turn_contract(
    db: Session, test: Any, user_id: Optional[str], model: Any = None
) -> ContractResolution:
    """The evaluation contract a multi-turn test is judged by, interpreted if it has to be.

    ``model`` is the run's evaluation model; without one the user's default is resolved.
    Like ``ensure_contract`` this changes the test but doesn't commit: the session's owner
    does, and a test that isn't stored (an inline one) has nothing to commit.

    A config with no ``goal`` was never a candidate for interpretation, so it is usable with
    no contract and scored on the raw goal. Only an interpretation that came back unusable
    is not: the test must then report an Error, never a verdict nobody should trust.
    """
    if not is_multi_turn_config(getattr(test, "test_configuration", None) or {}):
        return ContractResolution(None, True)

    evaluation_contract = ensure_contract(db, test, user_id=user_id, model=model)
    usable, reason = contract_usability(evaluation_contract)
    if not usable:
        logger.warning("Test %s has no usable evaluation contract: %s", test.id, reason)
        return ContractResolution(None, False, reason)
    return ContractResolution(evaluation_contract.model_dump(mode="json", exclude_none=True), True)
