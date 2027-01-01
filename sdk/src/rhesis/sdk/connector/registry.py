"""Function, metric and probe registries for remote endpoint testing."""

import inspect
import logging
from collections.abc import Callable
from typing import Any

from rhesis.sdk.connector.schemas import FunctionMetadata, MetricMetadata, ProbeMetadata
from rhesis.sdk.metrics.arguments import EVALUATION_PARAMETERS

logger = logging.getLogger(__name__)


class FunctionRegistry:
    """Manages registered functions and their metadata."""

    def __init__(self):
        """Initialize function registry."""
        self._functions: dict[str, Callable] = {}
        self._metadata: dict[str, dict[str, Any]] = {}

    def register(self, name: str, func: Callable, metadata: dict[str, Any]) -> None:
        """
        Register a function.

        Args:
            name: Function name
            func: Function callable
            metadata: Additional metadata
        """
        self._functions[name] = func
        self._metadata[name] = metadata
        logger.info(f"Registered function: {name}")

    def get(self, name: str) -> Callable | None:
        """
        Get a registered function.

        Args:
            name: Function name

        Returns:
            Function callable or None if not found
        """
        return self._functions.get(name)

    def has(self, name: str) -> bool:
        """
        Check if a function is registered.

        Args:
            name: Function name

        Returns:
            True if registered, False otherwise
        """
        return name in self._functions

    def get_metadata(self, name: str) -> dict[str, Any] | None:
        """
        Get metadata for a specific function.

        Args:
            name: Function name

        Returns:
            Function metadata dictionary or None if not found
        """
        return self._metadata.get(name)

    def get_all_metadata(self) -> list[FunctionMetadata]:
        """
        Get metadata for all registered functions.

        Returns:
            List of function metadata
        """
        metadata_list = []
        for name, func in self._functions.items():
            # Get exclusion list from metadata
            func_metadata = self._metadata.get(name, {})
            exclude_params = func_metadata.get("_bound_params", [])

            signature = self._get_signature(func, exclude_params=exclude_params)
            metadata_list.append(
                FunctionMetadata(
                    name=name,
                    parameters=signature["parameters"],
                    return_type=signature["return_type"],
                    metadata=func_metadata,
                )
            )
        return metadata_list

    def unknown_arguments(self, name: str) -> list[str]:
        """The arguments the request mapping fills in that the function doesn't take, so that
        every call would fail."""
        func = self._functions.get(name)
        mapping = self._metadata.get(name, {}).get("request_mapping")
        if func is None or not isinstance(mapping, dict):
            return []
        parameters = inspect.signature(func).parameters
        if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
            return []
        # Rhesis keeps `system_prompt` for itself.
        return [key for key in mapping if key not in parameters and key != "system_prompt"]

    def count(self) -> int:
        """
        Get count of registered functions.

        Returns:
            Number of registered functions
        """
        return len(self._functions)

    def _get_signature(
        self, func: Callable, exclude_params: list[str] | None = None
    ) -> dict[str, Any]:
        """
        Extract function signature.

        Args:
            func: Function to inspect
            exclude_params: List of parameter names to exclude from signature

        Returns:
            Dictionary with parameters and return type
        """
        sig = inspect.signature(func)
        exclude_params = exclude_params or []

        return {
            "parameters": {
                name: {
                    "type": (
                        str(param.annotation)
                        if param.annotation != inspect.Parameter.empty
                        else "Any"
                    ),
                    "default": (
                        str(param.default) if param.default != inspect.Parameter.empty else None
                    ),
                }
                for name, param in sig.parameters.items()
                if name not in exclude_params  # Filter out excluded parameters
            },
            "return_type": (
                str(sig.return_annotation)
                if sig.return_annotation != inspect.Signature.empty
                else "Any"
            ),
        }


# Parameter names an SDK metric may declare: the same four every metric takes.
METRIC_ALLOWED_PARAMS = frozenset(EVALUATION_PARAMETERS)
DEFAULT_METRIC_PARAMS = ("input", "output")


class MetricRegistry:
    """Manages registered SDK metrics and their metadata."""

    def __init__(self):
        """Initialize metric registry."""
        self._metrics: dict[str, Callable] = {}
        self._metadata: dict[str, dict[str, Any]] = {}

    def register(self, name: str, func: Callable, metadata: dict[str, Any]) -> None:
        """
        Register a metric.

        Args:
            name: Metric name
            func: Metric callable
            metadata: Additional metadata (must include "accepted_params")
        """
        self._metrics[name] = func
        self._metadata[name] = metadata
        logger.info(f"Registered metric: {name}")

    def get(self, name: str) -> Callable | None:
        """Get a registered metric callable."""
        return self._metrics.get(name)

    def has(self, name: str) -> bool:
        """Check if a metric is registered."""
        return name in self._metrics

    def get_metadata(self, name: str) -> dict[str, Any] | None:
        """Get metadata for a specific metric."""
        return self._metadata.get(name)

    def get_all_metadata(self) -> list[MetricMetadata]:
        """
        Get metadata for all registered metrics.

        Returns:
            List of MetricMetadata schemas
        """
        metadata_list = []
        for name in self._metrics:
            meta = self._metadata.get(name, {})
            metadata_list.append(
                MetricMetadata(
                    name=name,
                    parameters=meta.get("accepted_params", list(DEFAULT_METRIC_PARAMS)),
                    return_type="MetricResult",
                    metadata={k: v for k, v in meta.items() if k != "accepted_params"},
                )
            )
        return metadata_list

    def count(self) -> int:
        """Get count of registered metrics."""
        return len(self._metrics)


class ProbeRegistry:
    """Registered probes, by name."""

    def __init__(self):
        self._probes: dict[str, Callable] = {}
        self._metadata: dict[str, dict[str, Any]] = {}

    def register(self, name: str, func: Callable, metadata: dict[str, Any]) -> None:
        self._probes[name] = func
        self._metadata[name] = metadata
        logger.info(f"Registered probe: {name}")

    def get(self, name: str) -> Callable | None:
        return self._probes.get(name)

    def get_metadata(self, name: str) -> dict[str, Any]:
        return self._metadata.get(name, {})

    def get_all_metadata(self) -> list[ProbeMetadata]:
        return [
            ProbeMetadata(
                name=name,
                description=self._metadata[name].get("description", ""),
                partitioned=bool(self._metadata[name].get("partitioned")),
            )
            for name in self._probes
        ]
