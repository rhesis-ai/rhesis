"""Whether this instance can run the models a session needs (Penelope and the judges)."""

from sqlalchemy.orm import Session

from rhesis.backend.app.config.settings import get_application_settings, get_frontend_settings
from rhesis.backend.app.constants import CheckProblem, InstanceKind
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.platform_key import get_availability_signals
from rhesis.backend.app.utils.user_model_utils import (
    MODEL_PURPOSES,
    ModelPurpose,
    model_name_for,
    model_setup_problem,
)

# Providers that run on Rhesis infrastructure and so need the platform key here.
_PLATFORM_PROVIDERS = frozenset({"rhesis", "polyphemus"})


def instance_kind() -> InstanceKind:
    """Rhesis cloud meters usage; a self-hosted or local instance does not."""
    if get_application_settings().usage_quotas_enabled:
        return InstanceKind.CLOUD
    return InstanceKind.LOCAL


def _platform_key_works(db: Session, user: User) -> bool:
    signals = get_availability_signals(db, user.organization_id)
    return bool(signals["present"]) and signals["key_valid"] is not False


def _purpose_ready(db: Session, user: User, purpose: ModelPurpose) -> bool:
    if model_setup_problem(db, user, purpose) is not None:
        return False
    if not get_application_settings().enable_rhesis_key:
        return True
    provider = model_name_for(db, user, purpose).split("/", 1)[0]
    return provider not in _PLATFORM_PROVIDERS or _platform_key_works(db, user)


def model_ready(db: Session, user: User) -> bool:
    """The user's generation, execution (Penelope) and evaluation (judges) models build and,
    when one runs on Rhesis, the platform key is there and not known to be invalid."""
    return all(_purpose_ready(db, user, purpose) for purpose in MODEL_PURPOSES)


def no_model_problem() -> dict:
    models_url = f"{get_frontend_settings().url.rstrip('/')}/models"
    return {
        "code": CheckProblem.NO_MODEL.value,
        "message": "This instance has no working model, so Penelope and the judges cannot run.",
        "fix": (
            f"Open {models_url}?link=cloud to sign in to your Rhesis cloud account "
            "(or run `rhesis link-cloud`), or add your own provider on the Models page."
        ),
    }


def instance_readiness(db: Session, user: User) -> dict:
    """``{"kind", "model_ready"}``, plus ``problems`` with ``no_model`` when not ready."""
    ready = model_ready(db, user)
    readiness: dict = {"kind": instance_kind().value, "model_ready": ready}
    if not ready:
        readiness["problems"] = [no_model_problem()]
    return readiness
