"""Base transformation mixin for bidirectional data transformation.

This module provides the core transformation logic used by all Ansible
and API dataclasses.
"""

import logging
from abc import ABC
from dataclasses import asdict
from typing import Any, Dict, Optional, Type, TypeVar, Union

from .types import TransformContext

logger = logging.getLogger(__name__)
T = TypeVar("T")


class BaseTransformMixin(ABC):
    """
    Base transformation mixin providing bidirectional data transformation.

    All Ansible dataclasses and API dataclasses inherit from this mixin.
    It provides generic transformation logic that works with the specific
    field mappings and transform functions defined in subclasses.

    Attributes:
        _field_mapping: Dict defining field mappings (set by subclasses)
        _transform_registry: Dict of transformation functions (set by subclasses)
    """

    # Subclasses must define these class variables
    _field_mapping: Optional[Dict] = None
    _transform_registry: Optional[Dict] = None
    require_unique_lookup = False

    @classmethod
    def to_operation_payload(
        cls,
        api_data: Any,
        operation: Any,
        *,
        include_null_fields: Optional[set] = None,
        omit_empty: bool = False,
        preserve_empty_fields: Optional[set] = None,
    ) -> dict:
        """Build an API body using the fields declared by an endpoint operation.

        This keeps custom action requests and the generic CRUD executor aligned
        with the same endpoint contract.
        """
        values = asdict(api_data) if hasattr(api_data, "__dataclass_fields__") else api_data
        include_null_fields = include_null_fields or set()
        preserve_empty_fields = preserve_empty_fields or set()
        payload = {}
        for field_name in operation.fields or []:
            if field_name not in values:
                continue
            value = values[field_name]
            if value is None and field_name not in include_null_fields:
                continue
            if value == "" and omit_empty and field_name not in preserve_empty_fields:
                continue
            payload[field_name] = value

        if getattr(operation, "flatten_body", False) and len(payload) == 1:
            return next(iter(payload.values()))
        return payload

    @classmethod
    def filter_find_results(cls, list_result: dict, api_data: Any, lookup_field: str, lookup_value: Any) -> dict:
        """Apply request-side constraints before selecting a unique list result.

        Most resources rely on API-side filters and do not need local filtering.
        """
        return list_result

    @staticmethod
    def _normalize_find_value(value: Any) -> Optional[str]:
        """Reduce an API field to a comparable scalar string.

        Foreign keys come back as a bare id, a nested object, or a URL-bearing
        dict depending on the endpoint and serializer.
        """
        if isinstance(value, dict):
            value = value.get("id")
        return None if value is None else str(value)

    @classmethod
    def filter_results_by_expected_params(cls, list_result: dict, expected: Optional[Dict[str, Any]]) -> dict:
        """Drop list rows that do not match every expected query parameter.

        A list-based find asks the API to narrow on a composite key and then
        selects the first row. When an endpoint does not honor one of those
        filters, the untouched row that comes back is a different resource,
        and selecting it silently reports an unrelated object as the match.
        Re-checking the filters locally keeps that from happening. The
        ID-based find path performs the equivalent validation already.

        Args:
            list_result: Raw list payload from the API.
            expected: Query parameters the caller asked the API to filter on.

        Returns:
            dict: ``list_result`` narrowed to the rows that genuinely match.
        """
        if not expected:
            return list_result

        matches = []
        for row in list_result.get("results") or []:
            if not isinstance(row, dict):
                continue
            for key, wanted in expected.items():
                actual = row.get(key)
                if actual is None:
                    actual = row.get("%s_id" % key)
                if cls._normalize_find_value(actual) != cls._normalize_find_value(wanted):
                    break
            else:
                matches.append(row)

        filtered = dict(list_result)
        filtered["results"] = matches
        filtered["count"] = len(matches)
        filtered["next"] = None
        return filtered

    @classmethod
    def ensure_unique_find_result(cls, list_result: dict, lookup_field: str, lookup_value: Any) -> None:
        """Reject ambiguous list lookups before a Controller resource is selected."""
        results = list_result.get("results", [])
        if len(results) > 1 or list_result.get("count", len(results)) > 1 or list_result.get("next"):
            raise ValueError(f"Resource with {lookup_field}={lookup_value} matched multiple resources")

    @classmethod
    def select_exact_find_result(cls, list_result: dict, lookup_field: str, lookup_value: Any, *, case_sensitive: bool = True) -> dict:
        """Select one exact value from list results, ignoring server-side partial matches.

        Args:
            list_result: API response containing a ``results`` list.
            lookup_field: Result field to compare.
            lookup_value: Requested field value.
            case_sensitive: Whether string matching should preserve case.

        Returns:
            The single result whose field exactly matches ``lookup_value``.

        Raises:
            ValueError: If no exact match exists or more than one exact match exists.
        """
        results = list_result.get("results", [])
        target = str(lookup_value)
        if not case_sensitive:
            target = target.casefold()
        matches = []
        for item in results:
            value = item.get(lookup_field)
            if value is None:
                continue
            candidate = str(value)
            if not case_sensitive:
                candidate = candidate.casefold()
            if candidate == target:
                matches.append(item)

        if not matches:
            raise ValueError(f"Resource with {lookup_field}={lookup_value} not found")
        if len(matches) > 1:
            raise ValueError(f"Resource with {lookup_field}={lookup_value} matched multiple resources")
        return matches[0]

    @classmethod
    def select_find_result(cls, list_result: dict, lookup_field: str, lookup_value: Any) -> dict:
        """Select the resource returned by a list-based find operation.

        Most resources retain the existing first-result behavior. Mixins that
        set ``require_unique_lookup`` reject ambiguous names instead of
        silently selecting an arbitrary resource.
        """
        results = list_result.get("results", [])
        if not results:
            raise ValueError(f"Resource with {lookup_field}={lookup_value} not found")
        if not cls.require_unique_lookup:
            return results[0]

        cls.ensure_unique_find_result(list_result, lookup_field, lookup_value)

        matches = [item for item in results if str(item.get(lookup_field)) == str(lookup_value)]
        if not matches:
            raise ValueError(f"Resource with {lookup_field}={lookup_value} not found")
        return matches[0]

    def to_ansible(self, context: Optional[Union[TransformContext, Dict[str, Any]]] = None) -> Any:
        """
        Transform from API format to Ansible format.

        Args:
            context: Optional TransformContext or dict (same as to_api)

        Returns:
            Ansible dataclass instance
        """
        logger.debug("Transforming %s to Ansible format", self.__class__.__name__)
        ctx = self._normalize_context(context)
        result = self._transform(target_class=self._get_ansible_class(), direction="reverse", context=ctx)
        logger.debug("Transformation to Ansible format completed: %s", result.__class__.__name__)
        return result

    @staticmethod
    def _normalize_context(context: Optional[Union[TransformContext, Dict[str, Any]]]) -> TransformContext:
        """
        Normalize context to TransformContext dataclass.

        Args:
            context: TransformContext or dict

        Returns:
            TransformContext instance
        """
        if context is None:
            raise ValueError("Context is required for transformation")

        if isinstance(context, TransformContext):
            return context

        if isinstance(context, dict):
            # Convert dict to TransformContext for backward compatibility
            return TransformContext(
                manager=context["manager"], session=context["session"], cache=context.get("cache", {}), api_version=context.get("api_version", "1")
            )

        raise TypeError(f"Context must be TransformContext or dict, got {type(context)}")

    def _transform(self, target_class: Type[T], direction: str, context: TransformContext) -> T:
        """
        Generic bidirectional transformation logic.

        Args:
            target_class: Target dataclass type to instantiate
            direction: 'forward' (Ansible->API) or 'reverse' (API->Ansible)
            context: Context dict for transformation functions

        Returns:
            Instance of target_class with transformed data
        """
        logger.debug("Starting %s transformation: %s -> %s", direction, self.__class__.__name__, target_class.__name__)

        # Convert self to dict
        source_data = asdict(self)
        logger.debug("Source data keys: %s", list(source_data.keys()))

        transformed_data = {}

        # Get field mapping from subclass
        mapping = self._field_mapping or {}
        logger.debug("Field mapping contains %s fields", len(mapping))

        # Apply mapping based on direction
        if direction == "forward":
            transformed_data = self._apply_forward_mapping(source_data, mapping, context)
        elif direction == "reverse":
            transformed_data = self._apply_reverse_mapping(source_data, mapping, context)
        else:
            raise ValueError(f"Invalid direction: {direction}")

        logger.debug("Transformed data keys: %s", list(transformed_data.keys()))

        # Allow subclass post-processing hook
        transformed_data = self._post_transform_hook(transformed_data, direction, context)

        # Create and return target class instance
        result = target_class(**transformed_data)
        logger.debug("Created %s instance successfully", target_class.__name__)
        return result

    def _apply_forward_mapping(self, source_data: dict, mapping: dict, context: TransformContext) -> dict:
        """
        Apply forward mapping (Ansible -> API).

        Args:
            source_data: Source data as dict
            mapping: Field mapping configuration
            context: Transform context

        Returns:
            Transformed data dict
        """
        result = {}

        for ansible_field, spec in mapping.items():
            # Get value from source
            value = self._get_nested(source_data, ansible_field)

            if value is None:
                continue

            # Apply forward transformation if specified
            if isinstance(spec, dict) and "forward_transform" in spec:
                transform_name = spec["forward_transform"]
                value = self._apply_transform(value, transform_name, context)

            # Get target field name
            if isinstance(spec, str):
                target_field = spec
            elif isinstance(spec, dict):
                target_field = spec.get("api_field", ansible_field)
            else:
                target_field = ansible_field

            # Set in result
            self._set_nested(result, target_field, value)

        return result

    def _apply_reverse_mapping(self, source_data: dict, mapping: dict, context: TransformContext) -> dict:
        """
        Apply reverse mapping (API -> Ansible).

        Args:
            source_data: Source data as dict
            mapping: Field mapping configuration
            context: Transform context

        Returns:
            Transformed data dict
        """
        result = {}

        for ansible_field, spec in mapping.items():
            # Determine source field name
            if isinstance(spec, str):
                source_field = spec
            elif isinstance(spec, dict):
                source_field = spec.get("api_field", ansible_field)
            else:
                source_field = ansible_field

            # Get value from source
            value = self._get_nested(source_data, source_field)

            if value is None:
                continue

            # Apply reverse transformation if specified
            if isinstance(spec, dict) and "reverse_transform" in spec:
                transform_name = spec["reverse_transform"]
                value = self._apply_transform(value, transform_name, context)

            # Set in result
            self._set_nested(result, ansible_field, value)

        return result

    def _apply_transform(self, value: Any, transform_name: str, context: TransformContext) -> Any:
        """
        Apply a named transformation function.

        Args:
            value: Value to transform
            transform_name: Name of transform function in registry
            context: Transform context

        Returns:
            Transformed value
        """
        if self._transform_registry and transform_name in self._transform_registry:
            logger.debug("Applying transform '%s' to value: %s", transform_name, type(value).__name__)
            transform_func = self._transform_registry[transform_name]
            result = transform_func(value, context)
            logger.debug("Transform '%s' completed: %s", transform_name, type(result).__name__)
            return result
        logger.warning("Transform '%s' not found in registry, returning value unchanged", transform_name)
        return value

    def _get_nested(self, data: dict, path: str) -> Any:
        """
        Get value from nested dict using dot-delimited path.

        Args:
            data: Source dict
            path: Dot-delimited path (e.g., 'user.address.city')

        Returns:
            Value at path, or None if not found
        """
        keys = path.split(".")
        current = data

        for key in keys:
            if isinstance(current, dict):
                current = current.get(key)
                if current is None:
                    return None
            else:
                return None

        return current

    def _set_nested(self, data: dict, path: str, value: Any) -> None:
        """
        Set value in nested dict using dot-delimited path.

        Args:
            data: Target dict
            path: Dot-delimited path
            value: Value to set
        """
        keys = path.split(".")
        current = data

        # Navigate to parent
        for key in keys[:-1]:
            if key not in current:
                current[key] = {}
            current = current[key]

        # Set final value
        current[keys[-1]] = value

    def _post_transform_hook(self, data: dict, direction: str, context: TransformContext) -> dict:
        """
        Hook for module-specific post-processing after transformation.

        Subclasses can override this to add custom logic.

        Args:
            data: Transformed data
            direction: Transform direction
            context: Transform context

        Returns:
            Possibly modified data
        """
        return data

    @classmethod
    def _get_api_class(cls) -> Type:
        """
        Get the API dataclass type for this resource.

        Must be overridden by module-specific mixins.

        Returns:
            API dataclass type

        Raises:
            NotImplementedError: If not overridden
        """
        raise NotImplementedError(f"{cls.__name__} must implement _get_api_class()")

    @classmethod
    def _get_ansible_class(cls) -> Type:
        """
        Get the Ansible dataclass type for this resource.

        Must be overridden by module-specific mixins.

        Returns:
            Ansible dataclass type

        Raises:
            NotImplementedError: If not overridden
        """
        raise NotImplementedError(f"{cls.__name__} must implement _get_ansible_class()")

    def validate(self) -> bool:
        """
        Hook for module-specific validation.

        Subclasses can override to add custom validation logic.

        Returns:
            True if valid, False otherwise
        """
        return True
