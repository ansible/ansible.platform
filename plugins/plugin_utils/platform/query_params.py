"""Prepare query filters for the platform API clients."""

from typing import Any


def normalize_query_params(query_params: dict[str, Any] | None) -> dict[str, Any]:
    """Validate filters and encode membership lists without mutating caller input."""
    if not query_params:
        return {}

    normalized = {}
    for key, value in query_params.items():
        if value is None or (isinstance(value, (list, tuple)) and (not value or any(item is None for item in value))):
            raise ValueError(f"Query filter {key!r} has an empty value (None or []); set an explicit value or remove it")
        # Repeated filters are ANDed. An __in list needs one CSV operand.
        # Explicit OR and chain filters keep their existing grouping.
        if isinstance(value, (list, tuple)) and key.endswith("__in") and not key.startswith(("or__", "chain__")):
            value = ",".join(map(str, value))
        normalized[key] = value
    return normalized
