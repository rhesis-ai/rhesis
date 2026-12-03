"""Saved targets: a named target in a project that metrics use by id or name.

Editing a saved target changes what every metric using it judges, from their next run. It
holds what to judge, never how many units must pass: each metric keeps its own pass rule.
"""

from typing import Any, ClassVar, Dict, List, Optional, Union

from pydantic import field_serializer, field_validator

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors
from rhesis.sdk.metrics.saved_targets import SavedTargetReference, saved_definition
from rhesis.sdk.metrics.targets import Aggregation, Target

ENDPOINT = Endpoints.SAVED_TARGETS
#: The path under a saved target that lists the metrics using it.
_METRICS_PATH = "metrics"


class SavedTarget(BaseEntity):
    """A named target that metrics use: ``target=saved`` or ``target="<its name>"``.

    ``target`` takes a ``Target``, a preset's name (``"tool_call"``) or a dict, without a
    pass rule. ``target_summary`` and ``metric_count`` are read from the platform.

        saved = SavedTarget(
            name="Refund tool calls",
            target=Target.spans(kind="tool_call", name="issue_refund", within="billing_agent"),
        )
        saved.push()
        NumericJudge(..., target=saved.reference(aggregate="share", min_share=0.9))
    """

    endpoint: ClassVar[Endpoints] = ENDPOINT
    _push_required_fields: ClassVar[tuple[str, ...]] = ("name", "target")
    _read_only_fields: ClassVar[tuple[str, ...]] = (
        "target_summary",
        "target_summary_short",
        "metric_count",
    )

    id: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    target: Optional[Target] = None
    #: What it picks, in words, without a pass rule.
    target_summary: Optional[str] = None
    target_summary_short: Optional[str] = None
    #: How many metrics use it.
    metric_count: Optional[int] = None

    @field_validator("target", mode="before")
    @classmethod
    def _target(cls, value: Any) -> Optional[Target]:
        return None if value is None else saved_definition(value)

    @field_serializer("target")
    def _target_config(self, target: Optional[Target]) -> Optional[Dict[str, Any]]:
        # The stored form: a dumped default such as aggregate "all" reads as a pass rule.
        return target.to_config() if target is not None else None

    @handle_http_errors
    def push(self) -> Optional[Dict[str, Any]]:
        """Create or update it. An update changes what every metric using it judges."""
        response = super().push()
        if isinstance(response, dict):
            for field in self._read_only_fields:
                if field in response:
                    setattr(self, field, response[field])
        return response

    def reference(
        self,
        aggregate: Union[Aggregation, str] = Aggregation.ALL,
        min_share: Optional[float] = None,
    ) -> SavedTargetReference:
        """This saved target for a metric's ``target=``, with that metric's pass rule."""
        if not self.id and not self.name:
            raise ValueError("A saved target needs a name or an id to be used by a metric")
        return SavedTargetReference(
            id=self.id,
            name=self.name,
            definition=self.target,
            aggregate=aggregate,
            min_share=min_share,
        )

    @handle_http_errors
    def metrics(self) -> List[Dict[str, Any]]:
        """The metrics using it: id, name, class_name, backend_type and pass_rule_summary."""
        if not self.id:
            raise ValueError("Saved target has no id; push or pull it first")
        return APIClient().send_request(
            endpoint=ENDPOINT, method=Methods.GET, url_params=f"{self.id}/{_METRICS_PATH}"
        )


class SavedTargets(BaseCollection):
    """The project's saved targets: ``SavedTargets.all()``, ``SavedTargets.pull(name=...)``."""

    endpoint = ENDPOINT
    entity_class = SavedTarget
