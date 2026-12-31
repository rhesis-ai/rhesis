from typing import TYPE_CHECKING, Any, ClassVar, Dict, List, Optional

from pydantic import Field

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity
from rhesis.sdk.entities.run_metrics import MetricRef, metric_id_of

if TYPE_CHECKING:
    from rhesis.sdk.metrics.metric import Metric

ENDPOINT = Endpoints.REQUIREMENTS


class Requirement(BaseEntity):
    endpoint: ClassVar[Endpoints] = ENDPOINT
    name: Optional[str] = None
    description: Optional[str] = None
    id: Optional[str] = None
    # The metrics a test set kept as a file gives it: names, or metrics. On a saved one, use
    # get_metrics(), add_metric() and remove_metric().
    metrics: Optional[List[Any]] = Field(default=None, exclude=True)

    def get_metrics(self) -> List["Metric"]:
        """The metrics that judge this requirement.

        Raises:
            ValueError: If requirement ID is not set
        """
        from rhesis.sdk.metrics.stored import metrics_from_stored

        return metrics_from_stored(self._metrics_request(Methods.GET))

    def add_metric(
        self, metric: Optional[MetricRef] = None, *, metric_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Judge this requirement with a metric.

        Args:
            metric: A ``Metric``, its name or id, or a dict with an ``"id"`` key
            metric_id: The metric's id, in place of ``metric``

        Raises:
            ValueError: If requirement ID is not set, or the metric is not found
        """
        return self._metrics_request(Methods.POST, metric or metric_id)

    def remove_metric(
        self, metric: Optional[MetricRef] = None, *, metric_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Stop judging this requirement with a metric, given as for :meth:`add_metric`."""
        return self._metrics_request(Methods.DELETE, metric or metric_id)

    def _metrics_request(self, method: Methods, metric: Optional[MetricRef] = None) -> Any:
        if self.id is None:
            raise ValueError("Requirement ID is required")
        if metric is None and method is not Methods.GET:
            raise ValueError("Give the metric to add or remove")
        client = APIClient()
        path = metric_id_of(metric, client) if metric is not None else ""
        return client.send_request(
            endpoint=self.endpoint, method=method, url_params=f"{self.id}/metrics/{path}"
        )

    def get_annotations(self):
        """Every annotation on a test result linked to this requirement."""
        from rhesis.sdk.entities.annotation import Annotations

        if not self.id:
            raise ValueError("Requirement must have an ID to get annotations")
        return Annotations.for_requirement(self.id)


class Requirements(BaseCollection):
    endpoint = ENDPOINT
    entity_class = Requirement
