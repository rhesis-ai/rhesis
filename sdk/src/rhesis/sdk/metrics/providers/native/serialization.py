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
from typing import Any, Dict, Optional, TypeVar

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_entity import handle_http_errors, odata_text
from rhesis.sdk.metrics.base import MetricConfig
from rhesis.sdk.metrics.utils import (
    backend_config_to_sdk_config,
    metric_push_body,
    remember_settings,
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
        saved = client.send_request(Endpoints.METRICS, Methods.PUT, body, url_params=metric_id)
    else:
        saved = client.send_request(Endpoints.METRICS, Methods.POST, body)
    # What the platform noticed but didn't refuse, such as a target no recent trace matches.
    for warning in saved.get("warnings") or [] if isinstance(saved, dict) else []:
        warnings.warn(f"Metric {body.get('name')!r} was saved, but: {warning}", stacklevel=5)
    return saved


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

    @handle_http_errors
    def push(self) -> None:
        """
        Push the metric to the backend, with any settings changed since it was created.

        Raises:
            RhesisAPIError: If the API refuses it, with the API's message.
        """
        config = metric_push_body(take_edits(self), updating=self.id is not None)
        response = send_metric(config, self.id)
        if not isinstance(response, dict):
            return
        if self.id is None and "id" in response:
            self.id = response["id"]
            self.config.id = response["id"]
        # A saved target named by name comes back resolved, with its id and definition.
        from rhesis.sdk.metrics.saved_targets import take_pushed_saved_target

        take_pushed_saved_target(self, response)
        remember_settings(self)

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
        config = fetch_metric(cls.__name__, name=name, nano_id=nano_id)
        config = backend_config_to_sdk_config(config)
        return cls.from_dict(config)

    def to_config(self) -> MetricConfig:
        """
        Convert to config (must be implemented by the class using this mixin).

        Returns:
            MetricConfig: The metric configuration
        """
        raise NotImplementedError("Must be implemented by the class using this mixin")
