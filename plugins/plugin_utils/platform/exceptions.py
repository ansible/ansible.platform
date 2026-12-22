"""
Error Taxonomy for Platform Collection.

This module defines a hierarchy of exceptions for platform operations,
enabling proper error classification and retry logic.
"""

import json
import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# Keep Controller validation JSON intact for module results (AAP-105981).
# A prior 500-byte cap truncated bulk_host_create failure bodies (~685+ bytes).
MAX_ERROR_RESPONSE_BODY_BYTES = 65536


def _cap_utf8_text(text: str, max_bytes: int) -> str:
    """Truncate text so its UTF-8 encoding never exceeds ``max_bytes``.

    Uses ``errors="ignore"`` on the cut so an incomplete trailing multibyte
    sequence is dropped instead of being replaced with U+FFFD, which can push
    the re-encoded size past the cap.
    """
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def normalize_error_response_body(body: Any) -> Any:
    """Store an API error body for exception details without the old 500-byte trim.

    Parse JSON from the full body first so a byte cap cannot break Controller
    validation payloads. Cap only non-JSON text/bytes at
    ``MAX_ERROR_RESPONSE_BODY_BYTES``.
    """
    if body is None:
        return None
    if isinstance(body, (dict, list)):
        return body

    raw_bytes = body if isinstance(body, bytes) else None
    if isinstance(body, bytes):
        text = body.decode("utf-8", errors="replace")
    elif isinstance(body, str):
        text = body
    else:
        return body

    try:
        return json.loads(text)
    except (TypeError, ValueError):
        pass

    if raw_bytes is not None:
        if len(raw_bytes) <= MAX_ERROR_RESPONSE_BODY_BYTES:
            return raw_bytes
        return raw_bytes[:MAX_ERROR_RESPONSE_BODY_BYTES]
    return _cap_utf8_text(text, MAX_ERROR_RESPONSE_BODY_BYTES)


def _response_body_as_text(body: Any) -> str:
    """Decode bytes, preserve strings, and JSON-serialize mapping/list bodies."""
    if isinstance(body, bytes):
        return body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        return body
    if isinstance(body, (dict, list)):
        return json.dumps(body, default=str)
    return str(body)


def get_error_response_body(exception: Exception) -> str:
    """Return the complete raw response body attached to an exception, if any."""
    response = getattr(exception, "response", None)
    if response is not None:
        body = getattr(response, "text", None)
        if body:
            return _response_body_as_text(body)
        body = getattr(response, "content", None)
        if body:
            return _response_body_as_text(body)

    body = getattr(exception, "response_body", None)
    if body:
        return _response_body_as_text(body)

    details = getattr(exception, "details", None) or {}
    body = details.get("response_body") if isinstance(details, dict) else None
    if body:
        return _response_body_as_text(body)
    return ""


def format_error_response_body(exception: Exception) -> str:
    """Return a readable API response body attached to an exception, if any."""
    response = getattr(exception, "response", None)
    body = getattr(response, "text", None) if response is not None else None
    if not body:
        details = getattr(exception, "details", None) or {}
        body = details.get("response_body") or getattr(exception, "response_body", None)
    if not body:
        return ""

    body = _response_body_as_text(body)

    try:
        return str(json.loads(body))
    except (TypeError, ValueError):
        return str(body)


def get_error_response(exc: Exception) -> Optional[Dict[str, Any]]:
    """Return an API error response in the legacy module shape, if available.

    Used by bulk host create/delete (and similar) so Controllers validation
    details are preserved on ``result["response"]`` instead of only a generic
    HTTP status message.
    """
    error_details = getattr(exc, "details", None)
    if not isinstance(error_details, dict):
        error_details = {}

    status_code = error_details.get("status_code")
    if status_code is None:
        status_code = getattr(exc, "status_code", None)
    response_body = error_details.get("response_body")
    body_is_json = response_body is not None and not isinstance(response_body, (str, bytes))

    if response_body is None:
        api_response = getattr(exc, "response", None)
        if api_response is not None:
            status_code = getattr(api_response, "status_code", status_code)
            try:
                response_body = api_response.json()
                body_is_json = True
            except (AttributeError, TypeError, ValueError):
                response_body = getattr(api_response, "text", None)

    if response_body is None:
        return {"status_code": status_code} if status_code is not None else None

    if isinstance(response_body, bytes):
        response_body = response_body.decode("utf-8", errors="replace")
    if not body_is_json and isinstance(response_body, str):
        try:
            response_body = json.loads(response_body)
            body_is_json = True
        except ValueError:
            pass

    body_key = "json" if body_is_json else "text"
    return {"status_code": status_code, body_key: response_body}


class PlatformError(Exception):
    """
    Base exception for all platform-related errors.

    All platform exceptions inherit from this class, allowing
    catch-all error handling when needed.
    """

    def __init__(self, message: str, operation: Optional[str] = None, resource: Optional[str] = None, details: Optional[Dict[str, Any]] = None):
        """
        Initialize platform error.

        Args:
            message: Human-readable error message
            operation: Operation that failed (e.g., 'create', 'update', 'find')
            resource: Resource type (e.g., 'user', 'organization')
            details: Additional error details (e.g., HTTP status, response body)
        """
        super().__init__(message)
        self.message = message
        self.operation = operation
        self.resource = resource
        self.details = details or {}
        self.retryable = False

    def __str__(self) -> str:
        """Return formatted error message."""
        parts = [self.message]
        if self.operation:
            parts.append(f"Operation: {self.operation}")
        if self.resource:
            parts.append(f"Resource: {self.resource}")
        return " | ".join(parts)

    def to_dict(self) -> Dict[str, Any]:
        """
        Convert error to dictionary for serialization.

        Returns:
            Dictionary representation of error
        """
        return {"error_type": self.__class__.__name__, "message": self.message, "operation": self.operation, "resource": self.resource, "details": self.details}


class AuthenticationError(PlatformError):
    """
    Authentication failures.

    Raised when:
    - Invalid credentials provided
    - Token expired and refresh failed
    - Authentication endpoint returns 401/403
    """

    def __init__(self, message: str, operation: Optional[str] = None, resource: Optional[str] = None, details: Optional[Dict[str, Any]] = None):
        super().__init__(message, operation, resource, details)
        self.retryable = False  # Authentication errors are not retryable

    def get_suggestion(self) -> str:
        """Get suggestion for fixing authentication error."""
        if "token" in self.message.lower() or "expired" in self.message.lower():
            return "Check if token has expired. Provide a valid token or refresh token."
        elif "password" in self.message.lower() or "username" in self.message.lower():
            return "Verify username and password are correct."
        else:
            return "Check gateway credentials (username/password or token) are valid and have proper permissions."


class NetworkError(PlatformError):
    """
    Network/connection failures (retryable).

    Raised when:
    - Connection timeout
    - DNS resolution failure
    - Connection refused
    - Network unreachable
    - SSL/TLS errors (connection-level)
    """

    def __init__(
        self,
        message: str,
        operation: Optional[str] = None,
        resource: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        original_exception: Optional[Exception] = None,
    ):
        super().__init__(message, operation, resource, details)
        self.retryable = True  # Network errors are retryable
        self.original_exception = original_exception

    def get_suggestion(self) -> str:
        """Get suggestion for fixing network error."""
        if "timeout" in self.message.lower():
            return "Check network connectivity and gateway availability. Consider increasing timeout."
        elif "connection" in self.message.lower() or "refused" in self.message.lower():
            return "Verify gateway URL is correct and gateway service is running."
        elif "dns" in self.message.lower() or "resolve" in self.message.lower():
            return "Check DNS resolution for gateway hostname."
        elif "ssl" in self.message.lower() or "tls" in self.message.lower():
            return "Verify SSL certificate is valid. Use gateway_validate_certs=false for testing only."
        else:
            return "Check network connectivity and gateway availability."


class ValidationError(PlatformError):
    """
    Input validation errors (not retryable).

    Raised when:
    - Invalid input parameters
    - Missing required fields
    - Invalid data format
    - Constraint violations
    """

    def __init__(
        self,
        message: str,
        operation: Optional[str] = None,
        resource: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        invalid_fields: Optional[list] = None,
    ):
        super().__init__(message, operation, resource, details)
        self.retryable = False  # Validation errors are not retryable
        self.invalid_fields = invalid_fields or []

    def get_suggestion(self) -> str:
        """Get suggestion for fixing validation error."""
        if self.invalid_fields:
            fields_str = ", ".join(self.invalid_fields)
            return f"Check the following fields are valid: {fields_str}"
        else:
            return "Review input parameters and ensure all required fields are provided with valid values."


class ResourceNotFoundError(ValidationError, ValueError):
    """A lookup found no resource, with identity metadata independent of its message.

    Retain both existing validation-error and value-error catch behavior.
    Optional metadata also allows exception reconstruction by RPC pickling.
    """

    def __init__(
        self, message: str, *, endpoint: Optional[str] = None, lookup_field: Optional[str] = None, lookup_value: Any = None, service: Optional[str] = None
    ):
        super().__init__(message)
        self.endpoint = endpoint
        self.lookup_field = lookup_field
        self.lookup_value = lookup_value
        self.service = service
        self.details.update(endpoint=endpoint, lookup_field=lookup_field, lookup_value=lookup_value, service=service)


class APIError(PlatformError):
    """
    API-level errors (may be retryable).

    Raised when:
    - HTTP 4xx errors (client errors, may be retryable for some)
    - HTTP 5xx errors (server errors, usually retryable)
    - API returns error response
    - Rate limiting (429)
    """

    def __init__(
        self,
        message: str,
        operation: Optional[str] = None,
        resource: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        status_code: Optional[int] = None,
        response_body: Optional[Any] = None,
    ):
        super().__init__(message, operation, resource, details)
        self.status_code = status_code
        self.response_body = response_body if response_body is not None else {}

        # Determine if retryable based on status code
        if status_code:
            # 5xx errors are retryable (server errors)
            # 429 (rate limit) is retryable
            # 408 (timeout) is retryable
            # 4xx errors (except above) are generally not retryable
            self.retryable = status_code >= 500 or status_code in [408, 429]
        else:
            self.retryable = False

    @classmethod
    def from_sensitive_response(cls, error: Exception, operation: str) -> "APIError":
        """Keep HTTP status and operation without exposing the response body."""
        response = getattr(error, "response", None)
        details = getattr(error, "details", None) or {}
        status = getattr(error, "status_code", None) or getattr(response, "status_code", None) or getattr(error, "code", None) or details.get("status_code")
        if isinstance(status, int) and 100 <= status <= 599:
            return cls(f"API request failed: HTTP {status}", operation=operation, status_code=status)
        return cls(f"API request failed: {type(error).__name__}", operation=operation)

    def get_suggestion(self) -> str:
        """Get suggestion for fixing API error."""
        if self.status_code == 401:
            return "Authentication failed. Check credentials are valid and have proper permissions."
        elif self.status_code == 403:
            return "Access forbidden. Check user has required permissions for this operation."
        elif self.status_code == 404:
            return "Resource not found. Verify the resource exists or check the resource identifier."
        elif self.status_code == 409:
            return "Conflict. Resource may already exist or be in use. Check for duplicate resources."
        elif self.status_code == 422:
            return "Validation error. Check input parameters and required fields."
        elif self.status_code == 429:
            return "Rate limit exceeded. Wait before retrying or reduce request frequency."
        elif self.status_code >= 500:
            return "Server error. This may be temporary. Retry the operation."
        else:
            return "Check API response for details and verify input parameters."


class TimeoutError(PlatformError):
    """
    Operation timeout errors (retryable).

    Raised when:
    - Request timeout exceeded
    - Operation takes too long
    """

    def __init__(
        self,
        message: str,
        operation: Optional[str] = None,
        resource: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        timeout_seconds: Optional[float] = None,
    ):
        super().__init__(message, operation, resource, details)
        self.retryable = True  # Timeout errors are retryable
        self.timeout_seconds = timeout_seconds

    def get_suggestion(self) -> str:
        """Get suggestion for fixing timeout error."""
        if self.timeout_seconds:
            return f"Operation timed out after {self.timeout_seconds}s. Consider increasing gateway_request_timeout or check network/gateway performance."
        else:
            return "Operation timed out. Consider increasing gateway_request_timeout or check network/gateway performance."


class WaitTimeoutError(PlatformError):
    """Raised when wait_for_completion exceeds the configured timeout.

    The remote job keeps running on the server; only the client stopped watching.
    The last polled result is available via ``last_result`` so callers can still
    report the job's id/status to the user.
    """

    def __init__(
        self,
        message: str,
        operation: Optional[str] = None,
        resource: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        timeout_seconds: Optional[float] = None,
        last_result: Optional[Dict[str, Any]] = None,
    ):
        _details = dict(details or {})
        if last_result is not None:
            _details["last_result"] = last_result
        super().__init__(message, operation, resource, _details)
        self.retryable = False
        self.timeout_seconds = timeout_seconds
        self.last_result = last_result or {}


def classify_exception(exception: Exception, operation: Optional[str] = None, resource: Optional[str] = None) -> PlatformError:
    """
    Classify a generic exception into platform error taxonomy.

    Args:
        exception: Exception to classify
        operation: Operation that failed
        resource: Resource type

    Returns:
        Classified PlatformError
    """
    import requests

    # If already a PlatformError, return as-is
    if isinstance(exception, PlatformError):
        return exception

    # Classify based on exception type
    if isinstance(exception, requests.exceptions.Timeout):
        return TimeoutError(
            message=f"Request timed out: {str(exception)}",
            operation=operation,
            resource=resource,
            details={"original_exception": str(exception)},
            timeout_seconds=getattr(exception, "timeout", None),
        )

    elif isinstance(exception, requests.exceptions.ConnectionError):
        return NetworkError(
            message=f"Connection error: {str(exception)}",
            operation=operation,
            resource=resource,
            details={"original_exception": str(exception)},
            original_exception=exception,
        )

    elif isinstance(exception, requests.exceptions.SSLError):
        return NetworkError(
            message=f"SSL error: {str(exception)}",
            operation=operation,
            resource=resource,
            details={"original_exception": str(exception), "error_type": "ssl"},
            original_exception=exception,
        )

    elif isinstance(exception, requests.exceptions.HTTPError):
        status_code = None
        response = getattr(exception, "response", None)
        response_body = get_error_response_body(exception)
        if response is not None:
            status_code = getattr(response, "status_code", None)
        details = {"status_code": status_code, "original_exception": str(exception)}
        if response_body:
            details["response_body"] = normalize_error_response_body(response_body)
        return APIError(
            message=f"{status_code} {str(exception)}" if status_code else str(exception),
            operation=operation,
            resource=resource,
            details=details,
            status_code=status_code,
            response_body=response_body,
        )

    elif isinstance(exception, ValueError) and ("auth" in str(exception).lower() or "credential" in str(exception).lower()):
        return AuthenticationError(
            message=f"Authentication error: {str(exception)}", operation=operation, resource=resource, details={"original_exception": str(exception)}
        )

    elif isinstance(exception, ValueError):
        return ValidationError(
            message=f"Validation error: {str(exception)}", operation=operation, resource=resource, details={"original_exception": str(exception)}
        )

    else:
        # Generic platform error for unclassified exceptions
        return PlatformError(
            message=f"Unexpected error: {str(exception)}",
            operation=operation,
            resource=resource,
            details={"original_exception": str(exception), "exception_type": type(exception).__name__},
        )
