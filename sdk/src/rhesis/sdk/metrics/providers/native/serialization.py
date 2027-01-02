"""Serialization and backend sync functionality for native judge metrics.

This module provides common serialization and backend synchronization functionality:
- SerializationMixin: Methods for serialization (to_config, from_config, to_dict, from_dict)
- BackendSyncMixin: Methods for backend synchronization (push, pull)

These mixins are used by all judge classes to provide consistent serialization
and backend interaction capabilities.
"""

import inspect
import warnings
from dataclasses import asdict
from typing import Any, Callable, Dict, List, Optional, TypeVar

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.config import METRIC_SAVE_TIMEOUT
from rhesis.sdk.entities.base_entity import handle_http_errors, odata_text
from rhesis.sdk.metrics.base import MetricConfig
from rhesis.sdk.metrics.metric_input import SDK_FILES
from rhesis.sdk.metrics.saved_model import note_saved, saved_model_id
from rhesis.sdk.metrics.utils import (
    backend_config_to_sdk_config,
    metric_push_body,
    remember_settings,
    replacing,
    set_explanation,
    take_edits,
)

T = TypeVar("T")


class SerializationMixin:
    """Mixin providing serialization methods for judge metrics."""

    config: MetricConfig  # Expected to be set by the class using this mixin

    def to_config(self) -> MetricConfig:
        """
        Convert the metric to a MetricConfig.

        Note: Subclasses should override this method to add their own parameters.

        Returns:
            MetricConfig: The metric configuration
        """
        return self.config

    @classmethod
    def from_config(cls: type[T], config: MetricConfig) -> T:
        """
        Create a metric from a config object.

        Args:
            config: Metric configuration

        Returns:
            T: Metric instance

        Raises:
            ValueError: If config is invalid
        """
        # Get __init__ parameter names automatically
        init_params = inspect.signature(cls.__init__).parameters
        config_dict = asdict(config)

        # Only pass parameters that __init__ accepts
        filtered_params = {k: v for k, v in config_dict.items() if k in init_params}
        # A followed saved target reaches __init__ through target, which carries it.
        if config.saved_target is not None and "target" in init_params:
            filtered_params["target"] = config.saved_target

        metric = cls(**filtered_params)
        set_explanation(metric, config.explanation)
        return metric

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert the metric to a dictionary.

        Returns:
            Dict[str, Any]: Dictionary representation of the metric
        """
        return asdict(self.to_config())

    @classmethod
    def from_dict(cls: type[T], config: Dict[str, Any]) -> T:
        """
        Create a metric from a dictionary.

        Note: Subclasses should override this method to handle their specific config types.

        Args:
            config: Dictionary configuration

        Returns:
            T: Metric instance

        Raises:
            NotImplementedError: Must be implemented by subclasses
        """
        raise NotImplementedError("Subclasses should override this method")


def send_metric(body: Dict[str, Any], metric_id: Optional[str]) -> Dict[str, Any]:
    """Create the metric, or update the one with ``metric_id``."""
    client = APIClient()
    if metric_id is not None:
        saved = client.send_request(
            Endpoints.METRICS,
            Methods.PUT,
            body,
            url_params=metric_id,
            timeout=METRIC_SAVE_TIMEOUT,
        )
    else:
        saved = client.send_request(
            Endpoints.METRICS, Methods.POST, body, timeout=METRIC_SAVE_TIMEOUT
        )
    # What the platform noticed but didn't refuse, such as a target no recent trace matches.
    for warning in saved.get("warnings") or [] if isinstance(saved, dict) else []:
        warnings.warn(
            f"Metric {body.get('name')!r} was saved, but: {warning}", skip_file_prefixes=SDK_FILES
        )
    return saved


def save_metric(
    metric: Any, make_body: Callable[[MetricConfig, bool], Dict[str, Any]], overwrite: bool
) -> None:
    """Create or update ``metric`` with the body ``make_body(config, updating)`` gives."""
    take_edits(metric)
    config = metric.to_config() if hasattr(metric, "to_config") else metric.config
    metric_id = metric.id or _same_name(metric, overwrite)
    if metric.id:
        _refuse_renaming_to_a_taken_name(metric)
    elif metric_id:
        config = replacing(metric, config)

    body = make_body(config, metric_id is not None)
    model_id = saved_model_id(metric)
    _, stored_model_id = metric._saved
    # An explicit null puts the metric back on the default model.
    if model_id != stored_model_id or not metric.id:
        body["model_id"] = model_id
    response = send_metric(body, metric_id)
    if not isinstance(response, dict):
        return
    if metric.id is None and (metric_id or "id" in response):
        metric.id = metric.config.id = metric_id or response["id"]
    # A saved target named by name comes back resolved, with its id and definition.
    from rhesis.sdk.metrics.saved_targets import take_pushed_saved_target

    take_pushed_saved_target(metric, response)
    remember_settings(metric)
    note_saved(metric, {"model_id": model_id})


def definition_body(metric: Any) -> Dict[str, Any]:
    """The body that would create ``metric``, for the test set whose file defines it."""
    take_edits(metric)
    config = metric.to_config() if hasattr(metric, "to_config") else metric.config
    body = {
        **metric._push_body(config, updating=False),
        "explanation": metric.explanation,
        "model_id": saved_model_id(metric),
    }
    return {name: value for name, value in body.items() if value is not None}


def _named(name: Optional[str]) -> List[Dict[str, Any]]:
    """The stored metrics with this name, in any case, as ``Metrics.pull`` finds them."""
    if not name:
        return []
    found = APIClient().send_request(
        Endpoints.METRICS,
        Methods.GET,
        params={"$filter": f"tolower(name) eq {odata_text(name.lower())}"},
    )
    return found if isinstance(found, list) else []


def _same_name(metric: Any, overwrite: bool) -> Optional[str]:
    """The id of the stored metric to overwrite, or None when the name is free."""
    found = _named(metric.name)
    if not found:
        return None
    ids = ", ".join(str(record.get("id")) for record in found)
    if not overwrite:
        raise ValueError(
            f"A metric named {metric.name!r} already exists ({ids}). To replace its settings "
            "with these, call push(overwrite=True). To keep it, give this one another name."
        )
    if len(found) > 1:
        raise ValueError(
            f"{len(found)} metrics are named {metric.name!r} ({ids}), so it is not clear which "
            "to overwrite. Delete those you don't need, with Metrics.pull(id=...).delete()."
        )
    stored, own = (found[0].get("class_name"), found[0].get("score_type")), _kind(metric)
    if stored != own:
        raise ValueError(
            f"Metric {metric.name!r} ({ids}) is of another kind ({' '.join(map(str, stored))}, "
            f"not {' '.join(map(str, own))}), so it can't be overwritten. Delete it first, or "
            "give this one another name."
        )
    return ids


def _kind(metric: Any) -> tuple:
    """What a metric keeps for good: its class, and whether it gives a score or a category."""
    score_type = metric.score_type
    return metric.class_name, getattr(score_type, "value", score_type)


def _refuse_renaming_to_a_taken_name(metric: Any) -> None:
    stored_name, _ = metric._saved
    if not stored_name or not metric.name or metric.name.lower() == stored_name.lower():
        return
    if taken := [
        str(r.get("id")) for r in _named(metric.name) if str(r.get("id")) != str(metric.id)
    ]:
        raise ValueError(
            f"Metric {stored_name!r} can't be renamed to {metric.name!r}: another metric has "
            f"that name ({', '.join(taken)})."
        )


def fetch_metric(
    class_name: str, name: Optional[str] = None, nano_id: Optional[str] = None
) -> Dict[str, Any]:
    """The stored metric of ``class_name`` with this name or nano_id, as the API returns it.

    Raises:
        ValueError: If neither is given, none or several match, or it has another class.
    """
    if not name and not nano_id:
        raise ValueError("Either name or nano_id must be provided")

    filter_field = "nano_id" if nano_id else "name"
    filter_value = nano_id or name
    found = APIClient().send_request(
        Endpoints.METRICS,
        Methods.GET,
        params={"$filter": f"{filter_field} eq {odata_text(filter_value)}"},
    )
    if not found:
        raise ValueError(f"No metric found with {filter_field} {filter_value}")
    if len(found) > 1:
        raise ValueError(f"Multiple metrics found with name {name}, please use nano_id")

    metric = found[0]
    if metric["class_name"] != class_name:
        raise ValueError(f"Metric {metric.get('id')} is not a {class_name}")
    return metric


class BackendSyncMixin:
    """Mixin providing backend sync methods for judge metrics."""

    config: MetricConfig  # Expected to be set by the class using this mixin

    def _push_body(self, config: MetricConfig, updating: bool) -> Dict[str, Any]:
        return metric_push_body(config, updating)

    @handle_http_errors
    def push(self, overwrite: bool = False) -> None:
        """
        Push the metric to the backend, with any settings changed since it was created.

        Args:
            overwrite: Replace the settings of the stored metric with this name, if there is one.

        Raises:
            ValueError: If another metric has this name and ``overwrite`` is False.
            RhesisAPIError: If the API refuses it, with the API's message.
        """
        save_metric(self, self._push_body, overwrite)

    @classmethod
    def pull(cls: type[T], name: Optional[str] = None, nano_id: Optional[str] = None) -> T:
        """
        Pull the metric from the backend.

        Either 'name' or 'nano_id' must be provided to pull a metric from the backend.
        If 'name' is not unique (i.e., multiple metrics share the same name), an error
        will be raised and you will be asked to use 'nano_id' instead for disambiguation.

        Args:
            name: The name of the metric
            nano_id: The nano_id of the metric

        Returns:
            T: The metric instance

        Raises:
            ValueError: If neither name nor nano_id is provided
            ValueError: If no metric found or multiple metrics found with same name
            ValueError: If metric class doesn't match
        """
        record = fetch_metric(cls.__name__, name=name, nano_id=nano_id)
        metric = cls.from_dict(backend_config_to_sdk_config(dict(record)))
        note_saved(metric, record)
        return metric

    def to_config(self) -> MetricConfig:
        """
        Convert to config (must be implemented by the class using this mixin).

        Returns:
            MetricConfig: The metric configuration
        """
        raise NotImplementedError("Must be implemented by the class using this mixin")
