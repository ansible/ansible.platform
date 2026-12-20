"""Platform Manager - Persistent service for API communication.

This module provides the server-side manager that maintains persistent
connections to the platform API and handles all data transformations.
"""

from __future__ import annotations

import base64
import logging
import threading
import time
from multiprocessing.managers import BaseManager
from socketserver import ThreadingMixIn
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple
from urllib.parse import urlencode, urljoin

if TYPE_CHECKING:
    import requests

from ..platform.associations import associate_target_ids, build_association_operations
from ..platform.base_client import BaseAPIClient
from ..platform.config import GatewayConfig
from ..platform.credential_manager import get_credential_manager
from ..platform.exceptions import APIError, AuthenticationError, PlatformError, ResourceNotFoundError, format_error_response_body, get_error_response_body
from ..platform.idempotency import canonical_json_object
from ..platform.query_params import normalize_query_params
from ..platform.retry import SINGLE_ATTEMPT_METHODS, RetryConfig, retry_http_request
from ..platform.types import TransformContext, build_endpoint_request, should_omit_empty_update_string

logger = logging.getLogger(__name__)


def _get_requests():
    """Lazy import of requests to avoid ModuleNotFoundError during sanity import test."""
    import requests

    return requests


class PlatformService(BaseAPIClient):
    """
    Persistent platform service for experimental connection mode.

    This service maintains a persistent connection and handles all resource operations
    generically. It performs all transformations and API calls.

    Inherits from BaseAPIClient and shares the same interface as DirectHTTPClient:
    - Version detection (APIVersionRegistry, DynamicClassLoader)
    - Error taxonomy (exceptions.py, retry.py)
    - Credential management (credential_manager.py)
    - CRUD operations (transform mixins, endpoint operations)
    - Optimizations (caching, lookup helpers)

    Attributes (from BaseAPIClient):
        base_url: Platform base URL
        api_version: Detected/cached API version
        registry: Version registry
        loader: Class loader
        cache: Lookup cache (org names ↔ IDs, etc.)

    Additional Attributes:
        session: Persistent HTTP session (requests.Session)
        username: Authentication username
        password: Authentication password
        oauth_token: OAuth token for authentication
        verify_ssl: SSL verification flag
    """

    def __init__(self, config: GatewayConfig):
        """
        Initialize platform service.

        Args:
            config: Gateway configuration
        """
        super().__init__(config)

        self.credential_manager = get_credential_manager()
        self.credential_store = self.credential_manager.get_or_create_store(
            gateway_url=self.base_url,
            username=config.username,
            password=config.password,
            oauth_token=config.oauth_token,
            process_id=str(id(self)),  # Use object ID as process identifier
        )

        self.namespace_id = self.credential_store.namespace.namespace_id
        self.username, self.password, self.oauth_token = self.credential_store.get_auth_credentials()

        requests = _get_requests()
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Ansible Platform Collection", "Accept": "application/json", "Content-Type": "application/json"})

        self._auth_lock = threading.Lock()
        self._last_auth_error = None
        # Authentication records activity before the service is fully initialized.
        self._activity_lock = threading.Lock()
        self._active_waits = 0
        self._last_activity_monotonic = time.monotonic()

        try:
            self._authenticate()
            logger.info("PlatformService: Authentication successful")
        except Exception as e:
            logger.error("PlatformService: Authentication failed: %s", e)
            self._last_auth_error = e
            # Continue anyway - some operations might work without auth

        gw_version = self.get_api_version("gateway")
        self.session.headers.update({"X-API-Version": str(gw_version)})
        logger.info("PlatformService initialized with API v%s", gw_version)

        self._http_request_count = 0
        self._tls_handshake_count = 1  # 1 handshake when session is created
        self._lock = threading.Lock()

        self._shutdown_requested = False
        self._shutdown_lock = threading.Lock()

        self.retry_config = RetryConfig.from_gateway_config(config)

    def record_activity(self) -> None:
        """Mark the service as recently active (RPC or HTTP traffic)."""
        with self._activity_lock:
            self._last_activity_monotonic = time.monotonic()

    def seconds_since_last_activity(self) -> float:
        """Wall-clock elapsed seconds since the last record_activity() call."""
        with self._activity_lock:
            return time.monotonic() - self._last_activity_monotonic

    def should_exit_for_idle(self) -> bool:
        """True if idle_timeout is enabled and exceeded (and not already shutting down)."""
        if self.config.idle_timeout <= 0:
            return False
        with self._shutdown_lock:
            if self._shutdown_requested:
                return False
        with self._activity_lock:
            if self._active_waits:
                return False
            return time.monotonic() - self._last_activity_monotonic >= self.config.idle_timeout

    def _register_active_wait(self) -> None:
        """Keep the manager alive while a completion wait is in progress."""
        with self._activity_lock:
            self._active_waits += 1
            self._last_activity_monotonic = time.monotonic()

    def _release_active_wait(self) -> None:
        """Release a completion wait and restart the idle timeout."""
        with self._activity_lock:
            self._active_waits -= 1
            self._last_activity_monotonic = time.monotonic()

    def wait_for_completion(self, resource_url: str, timeout: Optional[float] = None, interval: Optional[float] = None, service: str = "gateway") -> dict:
        """Wait for a resource while preventing idle shutdown between polls."""
        self._register_active_wait()
        try:
            return super().wait_for_completion(resource_url, timeout=timeout, interval=interval, service=service)
        finally:
            self._release_active_wait()

    def _make_request(
        self,
        method: str,
        url: str,
        operation: str = "http_request",
        resource: str = "unknown",
        retry_config: Optional[RetryConfig] = None,
        **kwargs,
    ) -> "requests.Response":
        """
        Make HTTP request with retry logic (using decorator pattern).

        This method uses the retry decorator to handle retries automatically.

        Args:
            method: HTTP method ('get', 'post', 'put', 'patch', 'delete')
            url: Request URL
            operation: Operation name for error context
            resource: Resource type for error context
            retry_config: Optional per-request retry policy; defaults to the
                service-wide retry configuration.
            **kwargs: Additional arguments for requests method

        Returns:
            Response object

        Raises:
            PlatformError: Classified platform error
        """

        if method.upper() in SINGLE_ATTEMPT_METHODS:
            retry_config = RetryConfig(max_attempts=1)
        elif retry_config is None:
            retry_config = self.retry_config

        @retry_http_request(config=retry_config)
        def _execute_with_retry():
            response = self._request_with_auth_recovery(method, url, operation, resource, **kwargs)

            if response.status_code >= 400:
                response.raise_for_status()

            return response

        return _execute_with_retry()

    def _request_with_auth_recovery(self, method: str, url: str, operation: str, resource: str, **kwargs) -> "requests.Response":
        """Send one request, recovering once from an expired authentication token.

        This helper does not retry transient failures itself. :meth:`_make_request`
        wraps it with the shared retry policy, keeping transport and auth recovery
        separate from retry decisions.
        """
        self.record_activity()
        request_kwargs = kwargs.copy()
        request_kwargs.setdefault("timeout", self.request_timeout)
        request_kwargs.setdefault("verify", self.requests_verify)
        session_method = getattr(self.session, method.lower())

        def send_request():
            with self._lock:
                self._http_request_count += 1
            return session_method(url, **request_kwargs)

        response = send_request()
        if response.status_code == 401:
            if not self._handle_auth_error(response):
                raise AuthenticationError(
                    message="Authentication failed: HTTP 401",
                    operation=operation,
                    resource=resource,
                    details={"status_code": response.status_code, "url": url, "response_body": response.text[:500]},
                )

            response = send_request()
            if response.status_code == 401:
                raise AuthenticationError(
                    message="Authentication failed: HTTP 401",
                    operation=operation,
                    resource=resource,
                    details={"status_code": response.status_code, "url": url, "response_body": response.text[:500]},
                )

        return response

    def _authenticate(self) -> None:
        """Authenticate with the platform API."""
        requests = _get_requests()
        with self._auth_lock:
            username, password, oauth_token = self.credential_store.get_auth_credentials()

            # Use base URL — API version not known yet
            url = self.base_url

            if oauth_token:
                header = {"Authorization": f"Bearer {oauth_token}"}
                self.session.headers.update(header)
                try:
                    response = self.session.get(url, timeout=self.request_timeout, verify=self.requests_verify)
                    response.raise_for_status()
                    self._last_auth_error = None
                except requests.RequestException as e:
                    self._last_auth_error = e
                    raise ValueError(f"Authentication error with token: {e}") from e
            elif username and password:
                basic_str = base64.b64encode(f"{username}:{password}".encode("ascii"))
                header = {"Authorization": f"Basic {basic_str.decode('ascii')}"}
                self.session.headers.update(header)
                try:
                    response = self.session.get(url, timeout=self.request_timeout, verify=self.requests_verify)
                    response.raise_for_status()
                    self._last_auth_error = None
                except requests.RequestException as e:
                    self._last_auth_error = e
                    raise ValueError(f"Authentication error: {e}") from e
            else:
                error_msg = "Either oauth_token or username/password must be provided"
                self._last_auth_error = ValueError(error_msg)
                raise ValueError(error_msg)

        # Record activity so the idle monitor does not count auth work as idle time
        self.record_activity()

    def _check_token_expiration(self) -> Tuple[bool, Optional[float]]:
        """
        Check if current token is expired.

        Returns:
            Tuple of (is_expired, seconds_until_expiry)
        """
        return self.credential_manager.check_token_expiration(self.namespace_id)

    def _refresh_token(self) -> bool:
        """
        Attempt to refresh OAuth token.

        Returns:
            True if token was refreshed, False otherwise
        """
        with self._auth_lock:
            if not self.credential_store.token_info:
                logger.debug("No token info available for refresh")
                return False

            token_info = self.credential_store.token_info
            if not token_info.refresh_token:
                logger.debug("No refresh token available")
                return False

            # Note: actual refresh endpoint depends on Gateway API
            try:
                refresh_url = f"{self.base_url}/api/gateway/v1/auth/token/refresh/"
                response = self.session.post(
                    refresh_url, json={"refresh_token": token_info.refresh_token}, timeout=self.request_timeout, verify=self.requests_verify
                )

                if response.status_code == 200:
                    data = response.json()
                    new_token = data.get("access_token")
                    new_refresh_token = data.get("refresh_token", token_info.refresh_token)
                    expires_in = data.get("expires_in")

                    if new_token:
                        self.credential_store.update_token(token=new_token, refresh_token=new_refresh_token, expires_in=expires_in)
                        self.session.headers.update({"Authorization": f"Bearer {new_token}"})
                        logger.info("Token refreshed successfully")
                        # Record activity so the idle monitor does not treat a token refresh as idle time
                        self.record_activity()
                        return True
            except Exception as e:
                logger.warning("Token refresh failed: %s", e)

            return False

    def _re_authenticate(self) -> bool:
        """
        Re-authenticate using stored credentials.

        Returns:
            True if re-authentication succeeded, False otherwise
        """
        try:
            self._authenticate()
            return True
        except Exception as e:
            logger.error("Re-authentication failed: %s", e)
            return False

    def _handle_auth_error(self, response: "requests.Response") -> bool:
        """
        Handle authentication error (401) and attempt recovery.

        Args:
            response: HTTP response with 401 status

        Returns:
            True if authentication was recovered, False otherwise
        """
        if response.status_code != 401:
            return False

        logger.warning("Received 401 Unauthorized, attempting to recover authentication")

        creds = self.credential_store.get_auth_credentials()
        oauth_token = creds[2] if len(creds) > 2 else None
        if oauth_token and self._refresh_token():
            logger.info("Authentication recovered via token refresh")
            return True

        if self._re_authenticate():
            logger.info("Authentication recovered via re-authentication")
            return True

        logger.error("Failed to recover authentication")
        return False

    def _detect_api_version(self) -> str:
        """
        Detect platform API version dynamically from the live Gateway.

        Detection order:
          1. GET /api/gateway/v1/ping/ — read X-API-Version response header.
             If the ping returns 200 with no header, the /v1/ path is reachable
             so v1 is confirmed.  The JSON body is NOT parsed: the "version"
             field on this endpoint contains the *product* version (e.g. "2.6"
             for AAP Gateway 2.6.x), not the API version.
          2. If the ping endpoint returns non-2xx (older servers), fall back to
             GET /api/gateway/ and parse its X-API-Version header or
             ``current_version`` field.

        If all tiers fail, default to ``'1'``.  Never fall back to
        get_latest_version() — a collection that ships v2 must not assume
        the server supports v2.

        Returns:
            Version string (e.g., '1', '2')
        """
        requests = _get_requests()
        import os
        import re
        import sys
        from pathlib import Path

        supported = self.registry.get_supported_versions("gateway")

        _error_log_path = None
        try:
            socket_dir = os.environ.get("ANSIBLE_PLATFORM_SOCKET_DIR")
            if socket_dir:
                inventory_hostname = os.environ.get("ANSIBLE_PLATFORM_HOSTNAME", "localhost")
                _error_log_path = Path(socket_dir) / f"manager_error_{inventory_hostname}.log"
        except Exception:
            pass

        def _hdr_version(resp) -> str:
            """Extract API version from X-API-Version header; return '' if absent."""
            raw = resp.headers.get("X-API-Version", "").lstrip("v")
            if raw and raw in supported:
                return raw
            if raw:
                major = raw.split(".")[0]
                if major in supported:
                    return major
            return ""

        # ── Tier 1: /api/gateway/v1/ping/ ─────────────────────────────────
        try:
            ping_url = f"{self.base_url.rstrip('/')}/api/gateway/v1/ping/"
            logger.debug("PlatformService: version detection tier-1 %s", ping_url)

            response = self.session.get(ping_url, timeout=self.request_timeout, verify=self.requests_verify)
            response.raise_for_status()

            # Only trust the X-API-Version header from the ping endpoint.
            # The JSON body "version" field is the *product* version
            # (e.g. "2.6" for AAP Gateway 2.6.x), NOT the API version.
            # Parsing it would map "2.6" -> major "2" and select the wrong
            # API version on a server that only serves v1 paths.
            v = _hdr_version(response)
            if v:
                logger.info("PlatformService: API version locked in (tier-1 header): v%s", v)
                return v

            # Ping at /api/gateway/v1/ping/ succeeded but no X-API-Version header.
            # Successfully reaching the /v1/ path confirms API v1 is available.
            logger.info("PlatformService: tier-1 ping succeeded, no X-API-Version header — v1 confirmed")
            if "1" in supported:
                return "1"

        except requests.RequestException as e:
            logger.debug("PlatformService: tier-1 ping failed (%s) — trying tier-2", e)
        except Exception as e:
            logger.debug("PlatformService: tier-1 unexpected error (%s) — trying tier-2", e)

        # ── Tier 2: /api/gateway/ (all v1 servers expose this) ────────────
        try:
            root_url = f"{self.base_url.rstrip('/')}/api/gateway/"
            logger.debug("PlatformService: version detection tier-2 %s", root_url)

            response = self.session.get(root_url, timeout=self.request_timeout, verify=self.requests_verify)
            response.raise_for_status()

            v = _hdr_version(response)
            if v:
                logger.info("PlatformService: API version locked in (tier-2 header): v%s", v)
                return v

            if response.headers.get("Content-Type", "").startswith("application/json"):
                try:
                    body = response.json()
                    # current_version: "/api/gateway/v1/" or "1"
                    if "current_version" in body:
                        m = re.search(r"/v(\d+(?:\.\d+)?)/?$", str(body["current_version"]))
                        raw = m.group(1) if m else str(body["current_version"]).lstrip("v")
                        if raw in supported:
                            logger.info("PlatformService: API version locked in (tier-2 body): v%s", raw)
                            return raw
                        major = raw.split(".")[0]
                        if major in supported:
                            logger.info("PlatformService: API version locked in (tier-2 body major): v%s", major)
                            return major
                    # NOTE: "version" and "available_versions" are intentionally NOT
                    # parsed — "version" is the product version; "available_versions"
                    # lists routing, not collection endpoint compatibility.
                except (ValueError, KeyError, AttributeError) as e:
                    logger.debug("PlatformService: tier-2 body parse error: %s", e)

        except requests.RequestException as e:
            error_msg = f"PlatformService: tier-2 version detection failed: {e}"
            logger.warning(error_msg)
            print(error_msg, file=sys.stderr, flush=True)
        except Exception as e:
            logger.warning("PlatformService: tier-2 unexpected error: %s", e)

        # ── Tier 3: raise so get_api_version() returns uncached fallback ──
        if not supported:
            raise RuntimeError("CRITICAL: No API versions discovered in the collection's api/ directory!")
        raise RuntimeError("PlatformService: all gateway version detection tiers failed")

    def _probe_service_root(self, service):
        root_url = f"{self.base_url.rstrip('/')}/api/{service}/"
        logger.debug("PlatformService: probing service version at %s", root_url)
        response = self.session.get(root_url, timeout=self.request_timeout, verify=self.requests_verify)
        response.raise_for_status()
        headers = dict(response.headers)
        body = None
        if response.headers.get("Content-Type", "").startswith("application/json"):
            body = response.json()
        return headers, body

    def _build_url(self, endpoint: str, query_params: Optional[Dict] = None, *, service: str = None, api_version: str = None) -> str:
        """
        Build full URL for an endpoint.

        Args:
            endpoint: API endpoint path
            query_params: Optional query parameters

        Returns:
            Full URL string
        """
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        if not endpoint.startswith("/api/"):
            svc = service or "gateway"
            ver = api_version or self.get_api_version(svc)
            endpoint = f"/api/{svc}/v{ver}{endpoint}"
        if not endpoint.endswith("/") and "?" not in endpoint:
            endpoint = f"{endpoint}/"

        url = f"{self.base_url}{endpoint}"

        if query_params:
            url = f"{url}?{urlencode(normalize_query_params(query_params), doseq=True)}"

        return url

    def execute(self, operation: str, module_name: str, ansible_data_dict: dict) -> dict:
        """
        Execute a generic operation on any resource.

        This is the main entry point called by action plugins via RPC.

        Args:
            operation: Operation type ('create', 'update', 'delete', 'find', or mixin-supported 'resolve')
            module_name: Module name (e.g., 'user', 'organization')
            ansible_data_dict: Ansible dataclass as dict

        Returns:
            Result as dict (Ansible format) with timing information

        Raises:
            ValueError: If operation is unknown or execution fails
        """
        self.record_activity()
        logger.info("Executing %s on %s", operation, module_name)

        ansible_data_dict = dict(ansible_data_dict)
        # Pop action-only flags before building the resource dataclass.
        explicit_null_fields = frozenset(ansible_data_dict.pop("_platform_explicit_nulls", ()))
        include_nulls = ansible_data_dict.pop("_platform_enforced", False)
        force_update = ansible_data_dict.pop("_platform_force_update", False)
        check_mode = ansible_data_dict.pop("_platform_check_mode", False)
        find_by_name = ansible_data_dict.pop("_platform_find_by_name", False)
        if not isinstance(check_mode, bool):
            raise ValueError("_platform_check_mode must be a boolean")

        service = self.registry.get_service_for_module(module_name)
        if not service:
            raise ValueError(f"Module '{module_name}' not found in any service")
        service_version = self.get_api_version(service)

        AnsibleClass, APIClass, MixinClass = self.loader.load_classes_for_module(module_name, service_version)
        ansible_instance = AnsibleClass(**ansible_data_dict)
        context = TransformContext(
            manager=self,
            session=self.session,
            cache=self.cache,
            api_version=service_version,
            service=service,
            operation=operation,
            include_nulls_for_update=include_nulls,
            explicit_null_fields=explicit_null_fields,
            force_update=force_update,
            check_mode=check_mode,
            find_by_name=find_by_name,
        )

        try:
            has_mutation_plan = getattr(MixinClass, "is_singleton", False) and hasattr(MixinClass, "plan_mutation")
            if check_mode and operation != "find" and not has_mutation_plan:
                raise ValueError("Check mode through execute() is not supported for this operation")
            if has_mutation_plan and operation in {"create", "update", "delete"}:
                result = self._execute_singleton_mutation(module_name, ansible_instance, MixinClass, context)
            elif operation == "create":
                result = self._create_resource(ansible_instance, MixinClass, context)
            elif operation == "update":
                result = self._update_resource(ansible_instance, MixinClass, context)
            elif operation == "delete":
                result = self._delete_resource(ansible_instance, MixinClass, context)
            elif operation == "find":
                result = self._find_resource(ansible_instance, MixinClass, context)
            elif operation == "resolve":
                resolver = getattr(MixinClass, "resolve", None)
                if resolver is None:
                    raise ValueError("Resolve operation is not supported for %s" % module_name)
                result = resolver(ansible_instance, context)
            else:
                raise ValueError(f"Unknown operation: {operation}")

            return result

        except ResourceNotFoundError as e:
            error_detail = type(e).__name__ if module_name == "settings" else e
            logger.debug("Operation %s on %s: %s", operation, module_name, error_detail)
            raise
        except ValueError as e:
            error_detail = type(e).__name__ if module_name == "settings" else e
            logger.error("Operation %s on %s failed: %s", operation, module_name, error_detail)
            raise
        except Exception as e:
            error_detail = type(e).__name__ if module_name == "settings" else e
            logger.error(
                "Operation %s on %s failed: %s",
                operation,
                module_name,
                error_detail,
                exc_info=module_name != "settings",
            )
            raise

    def _create_resource(self, ansible_data: Any, mixin_class: type, context: TransformContext) -> dict:
        """
        Create resource with transformation.

        Args:
            ansible_data: Ansible dataclass instance
            mixin_class: Transform mixin class
            context: Transformation context

        Returns:
            Created resource as dict (Ansible format) with 'changed': True
        """
        # FORWARD TRANSFORM: Ansible -> API
        api_data = mixin_class.from_ansible_data(ansible_data, context)

        operations = self._create_update_endpoint_operations(mixin_class, ansible_data)
        api_result = self._execute_operations(operations, api_data, context, required_for="create")

        # REVERSE TRANSFORM: API -> Ansible
        if api_result:
            ansible_instance = mixin_class.from_api(api_result, context)
            from dataclasses import asdict

            ansible_result = asdict(ansible_instance)
            ansible_result["changed"] = True
            return ansible_result

        return {"changed": True}

    def _update_resource(self, ansible_data: Any, mixin_class: type, context: TransformContext) -> dict:
        """
        Update resource with transformation.

        Args:
            ansible_data: Ansible dataclass instance
            mixin_class: Transform mixin class
            context: Transformation context

        Returns:
            Updated resource as dict (Ansible format) with 'changed': True/False
        """
        resource_id = getattr(ansible_data, "id", None)
        is_singleton = getattr(mixin_class, "is_singleton", False)
        if not resource_id and not is_singleton:
            raise ValueError("Resource ID required for update operation")

        try:
            current_data = self._find_resource(ansible_data, mixin_class, context)
        except Exception:
            # If we can't fetch current state, assume change
            current_data = {}

        # FORWARD TRANSFORM: Ansible -> API
        api_data = mixin_class.from_ansible_data(ansible_data, context)
        operations = self._create_update_endpoint_operations(mixin_class, ansible_data)

        # Snapshot which fields are None after the forward transform — these are
        # fields the user did NOT explicitly provide.  We need this before the
        # current-data merge so we can later distinguish "restored from server"
        # fields from "user-supplied" fields when computing fields_to_null.
        update_op = next((op for op in operations.values() if getattr(op, "required_for", None) == "update"), None)
        user_unset_fields = set()
        if update_op:
            for field in getattr(update_op, "fields", []) or []:
                if getattr(api_data, field, None) is None:
                    user_unset_fields.add(field)

        # Restore only fields that the endpoint requires in every PATCH. Other
        # omitted fields stay out of the request and retain their stored values.
        missing_required_fields = []
        if update_op:
            current_dict = current_data if isinstance(current_data, dict) else {}
            for field in update_op.required_fields:
                current_value = current_dict.get(field) if current_data else None
                if current_data and hasattr(mixin_class, "get_update_value_from_current_data"):
                    current_value = mixin_class.get_update_value_from_current_data(field, current_dict)
                if getattr(api_data, field, None) is None:
                    if current_value is None:
                        missing_required_fields.append(field)
                    else:
                        setattr(api_data, field, current_value)
        if missing_required_fields:
            missing = ", ".join(sorted(missing_required_fields))
            raise ValueError("Cannot update resource: required update field(s) unavailable from task and current resource data: %s" % missing)

        # Enforced updates must clear omitted organization and credential
        # associations after the merge restores values from the current resource.
        fields_to_null: set = {field for field in context.explicit_null_fields if field in user_unset_fields}
        for field in fields_to_null:
            if hasattr(api_data, field):
                setattr(api_data, field, None)

        if context.service == "gateway" and context.include_nulls_for_update:
            for field in ("organization", "credential"):
                if field in user_unset_fields and hasattr(api_data, field):
                    setattr(api_data, field, None)
                    fields_to_null.add(field)

        # After the merge, let the mixin declare which fields must be sent as
        # null to clear server-side values that are incompatible with the new
        # resource state (e.g. role/team when map_type changes to is_superuser).
        # Only fields the user did NOT explicitly provide are eligible — if the
        # user provided an incompatible field the API will reject it with a clear
        # validation error, which is the correct behaviour.
        if hasattr(mixin_class, "get_fields_to_null_for_update"):
            candidate_fields = mixin_class.get_fields_to_null_for_update(api_data, context)
            for field in candidate_fields:
                if field in user_unset_fields:
                    fields_to_null.add(field)
                    setattr(api_data, field, None)  # keep api_data consistent

        # Avoid issuing PATCH when every requested update field already matches
        # the current resource. Keep this aligned with DirectHTTPClient so the
        # two supported client modes have the same idempotency contract.
        if update_op and update_op.fields and current_data and not context.force_update:
            would_update = {}
            json_object_fields = getattr(mixin_class, "_JSON_OBJECT_FIELDS", frozenset())
            get_idempotency_value = getattr(mixin_class, "get_idempotency_value_from_current_data", None)
            for field in update_op.fields:
                value = getattr(api_data, field, None)
                if value is not None and not should_omit_empty_update_string(field, value, update_op.clearable_string_fields):
                    would_update[field] = value

            def _current_value(field):
                if get_idempotency_value:
                    return get_idempotency_value(field, current_data, context)
                return current_data.get(field)

            current_values = {field: _current_value(field) for field in set(would_update) | fields_to_null}
            needs_update = any(
                current_values[field] is None
                or (
                    canonical_json_object(current_values[field]) != canonical_json_object(would_update[field])
                    if field in json_object_fields
                    else str(current_values[field]) != str(would_update[field])
                )
                for field in would_update
                if field not in {"modified", "created", "url", "state"} and current_values[field] != "$encrypted$"
            )
            if not needs_update:
                needs_update = any(current_values[field] is not None for field in fields_to_null)
            if not needs_update:
                result = dict(current_data)
                result["changed"] = False
                return result

        api_result = self._execute_operations(operations, api_data, context, required_for="update", fields_to_null=fields_to_null)
        api_result = self._complete_update_response(api_result, resource_id, mixin_class, context)

        # REVERSE TRANSFORM: API -> Ansible
        if api_result:
            ansible_instance = mixin_class.from_api(api_result, context)
            from dataclasses import asdict

            new_dict = asdict(ansible_instance)
            current_dict = current_data if isinstance(current_data, dict) else {}
            read_only_fields = {"id", "created", "modified", "url", "changed"}

            # Keep stored values for fields missing from a sparse response.
            # A confirmed null for a requested clear is a real state change.
            merged = dict(current_dict)
            for k, v in new_dict.items():
                cleared = k in fields_to_null and k in api_result and api_result[k] is None
                if v is not None or k not in merged or cleared:
                    merged[k] = v
            new_dict = merged

            # Primary: compare post-PATCH state vs pre-PATCH state.
            new_comparable = {k: v for k, v in new_dict.items() if k not in read_only_fields}
            current_comparable = {k: v for k, v in current_dict.items() if k not in read_only_fields}
            norm = self._normalize_for_compare
            changed = norm(new_comparable) != norm(current_comparable)

            # Secondary: compare each explicitly requested field against pre-PATCH state.
            # Catches sparse responses and fields the API ignores in its response.
            # Skip lookup field, state, API-normalized fields (e.g. slug), and internal
            # resolved fields (e.g. organization_id set by action plugin but not in API state).
            if not changed:
                lookup_field = mixin_class.get_lookup_field()
                api_normalized_fields = {"slug"}
                internal_fields = {"organization_id"}
                skip_fields = read_only_fields | {"state", lookup_field} | api_normalized_fields | internal_fields
                requested = asdict(ansible_data)
                for k, v in requested.items():
                    if k in skip_fields or v is None:
                        continue
                    if v == {} or v == []:
                        continue
                    current_val = current_dict.get(k)
                    if current_val is None and v is not None:
                        changed = True
                        break
                    if current_val is not None and norm(v) != norm(current_val):
                        # FK fields: user may provide a name string while the API
                        # stores an integer ID (e.g. http_port, service_cluster).
                        # The primary comparison already resolved both sides to
                        # integers via the API response, so skip string-vs-int
                        # mismatches here to avoid spurious changed=True.
                        if isinstance(v, str) and isinstance(current_val, int):
                            continue
                        # FK fields where from_api() converts int IDs to digit strings
                        # (e.g. service_cluster='5'): a non-digit name like 'eda-cluster'
                        # cannot be compared against a digit string without resolving it.
                        # The primary state comparison already handled the real change
                        # detection, so skip here to avoid false changed=True.
                        if isinstance(v, str) and isinstance(current_val, str) and not v.isdigit() and current_val.isdigit():
                            continue
                        changed = True
                        break

            new_dict["changed"] = changed
            return new_dict

        # No PATCH was needed (all requested fields are non-PATCH, e.g. organizations).
        # Still compare requested intent against current state so we report the change.
        from dataclasses import asdict

        current_dict = current_data if isinstance(current_data, dict) else {}
        if current_dict:
            read_only_fields = {"id", "created", "modified", "url", "changed"}
            api_normalized_fields = {"slug"}
            internal_fields = {"organization_id"}
            norm = self._normalize_for_compare
            lookup_field = mixin_class.get_lookup_field()
            skip_fields = read_only_fields | {"state", lookup_field} | api_normalized_fields | internal_fields
            requested = asdict(ansible_data)
            changed = False
            for k, v in requested.items():
                if k in skip_fields or v is None:
                    continue
                if v == {} or v == []:
                    continue
                current_val = current_dict.get(k)
                if current_val is None and v is not None:
                    changed = True
                    break
                if current_val is not None and norm(v) != norm(current_val):
                    # FK: str name vs int ID
                    if isinstance(v, str) and isinstance(current_val, int):
                        continue
                    # FK: non-digit name string vs digit string (from_api str() conversion)
                    # e.g. role_definition='my-role' vs '3100' — can't resolve without manager.
                    if isinstance(v, str) and isinstance(current_val, str) and not v.isdigit() and current_val.isdigit():
                        continue
                    changed = True
                    break
            result = dict(current_dict)
            result["changed"] = changed
            return result

        return {"changed": False}

    @staticmethod
    def _normalize_for_compare(value: Any) -> Any:
        """Normalize a value for change comparison so representation differences (e.g. int vs str dict keys) don't cause false changes."""
        if isinstance(value, dict):
            return {str(k): PlatformService._normalize_for_compare(v) for k, v in sorted(value.items(), key=lambda x: str(x[0]))}
        if isinstance(value, list):
            return [PlatformService._normalize_for_compare(item) for item in value]
        return value

    @staticmethod
    def _deep_merge_for_compare(current: Any, requested: Any) -> Any:
        """Merge current and requested for comparison; requested wins on conflicts.

        Preserves API-only keys in current so idempotent runs don't false-positive.
        """
        if not isinstance(current, dict) or not isinstance(requested, dict):
            return requested
        result = {}
        all_keys = set(str(k) for k in current) | set(str(k) for k in requested)
        for key in sorted(all_keys):
            c = current.get(key) if key in current else current.get(int(key)) if key.isdigit() else None
            r = requested.get(key) if key in requested else requested.get(int(key)) if key.isdigit() else None
            if r is None:
                result[key] = c
            elif c is None:
                result[key] = r
            elif isinstance(c, dict) and isinstance(r, dict):
                result[key] = PlatformService._deep_merge_for_compare(c, r)
            else:
                result[key] = r
        return result

    def _delete_resource(self, ansible_data: Any, mixin_class: type, context: TransformContext) -> dict:
        """
        Delete resource.

        Args:
            ansible_data: Ansible dataclass instance
            mixin_class: Transform mixin class
            context: Transformation context

        Returns:
            Empty dict (resource deleted)
        """
        operations = mixin_class.get_endpoint_operations()

        delete_op = None
        for op_name, op in operations.items():
            if op_name == "delete" or (op.required_for == "delete"):
                delete_op = op
                break

        if not delete_op:
            raise ValueError("No delete operation defined for this resource")

        resource_id = ansible_data.id
        if not resource_id or (isinstance(resource_id, str) and not str(resource_id).strip()):
            raise ValueError("Resource ID required for delete operation")

        path = delete_op.path
        if delete_op.path_params:
            for param in delete_op.path_params:
                if param == "id":
                    path = path.replace(f"{{{param}}}", str(resource_id))

        url = self._build_url(path, service=context.service, api_version=context.api_version)
        logger.debug("Calling DELETE %s", url)
        try:
            self._make_request("delete", url, operation="delete", resource=mixin_class.__name__)
        except APIError as exc:
            if exc.status_code == 404:
                return {"changed": False, "id": resource_id}
            raise
        self._invalidate_resource_lookup_cache(context.service, delete_op.path)
        return {"changed": True, "id": resource_id}

    def _find_resource(self, ansible_data: Any, mixin_class: type, context: TransformContext) -> dict:
        """
        Find resource by identifier.

        Supports three modes:
        1. Singleton (mixin.is_singleton=True): GET the fixed endpoint path directly
        2. ID lookup: GET /resource/{id}/
        3. List+filter: GET /resource/?field=value (including composite-key lookups)

        Args:
            ansible_data: Ansible dataclass instance
            mixin_class: Transform mixin class
            context: Transformation context

        Returns:
            Found resource as dict (Ansible format)
        """
        find_operations = getattr(mixin_class, "get_find_endpoint_operations", None)
        operations = find_operations(ansible_data) if find_operations else mixin_class.get_endpoint_operations()
        get_op = operations.get("get")
        list_op = operations.get("list")

        # --- Singleton resources (e.g. settings, subscriptions) ---
        if getattr(mixin_class, "is_singleton", False):
            if not get_op:
                raise ValueError("No GET operation defined for singleton resource")
            url = self._build_url(get_op.path, service=context.service, api_version=context.api_version)
            method = getattr(get_op, "method", "GET").upper()
            kwargs = {}
            if method == "POST":
                api_data = mixin_class.from_ansible_data(ansible_data, context)
                payload = {f: getattr(api_data, f) for f in (get_op.fields or []) if getattr(api_data, f, None) is not None}
                kwargs["json"] = payload
            resource = "settings" if self._is_gateway_settings_endpoint(context.service, get_op.path) else mixin_class.__name__
            response = self._make_request(method, url, operation="find", resource=resource, **kwargs)
            api_result = response.json()
            # Singleton result transforms may depend on original request inputs,
            # such as client-side filters that are never sent to the API.
            find_transform = getattr(mixin_class, "from_find_result", None)
            ansible_instance = find_transform(api_result, ansible_data, context) if find_transform else mixin_class.from_api(api_result, context)
            from dataclasses import asdict

            return asdict(ansible_instance)

        lookup_field = mixin_class.get_lookup_field()
        unique_value = getattr(ansible_data, lookup_field, None)
        if not context.find_by_name:
            unique_value = unique_value or getattr(ansible_data, "id", None)

        # Support composite-key lookups via get_find_list_query_params.
        # Use FK-resolved API data so query params contain IDs, not names.
        composite_params = {}
        find_api_data = None
        if hasattr(mixin_class, "get_find_list_query_params"):
            find_api_data = mixin_class.from_ansible_data(ansible_data, context)
            composite_params = mixin_class.get_find_list_query_params(find_api_data) or {}

        if not unique_value and not composite_params:
            raise ValueError(f"Cannot find resource: no {lookup_field} or id provided")

        # Resolve the resource ID to use for a direct GET lookup.
        # Priority: explicit id field -> numeric name field (caller passed an int PK).
        resolved_id = None
        if not context.find_by_name:
            if hasattr(ansible_data, "id") and ansible_data.id:
                resolved_id = ansible_data.id
            elif unique_value is not None and str(unique_value).strip().isdigit():
                # Caller passed an integer as the lookup field (e.g. name=1001),
                # meaning "look up by primary key".  Use GET /resource/{id}/ directly.
                resolved_id = int(str(unique_value).strip())

        if resolved_id:
            if not get_op:
                raise ValueError("No GET operation defined for this resource")
            url = self._build_url(get_op.path.replace("{id}", str(resolved_id)), service=context.service, api_version=context.api_version)
            response = self._make_request("get", url, operation="find", resource=mixin_class.__name__)
            api_result = response.json()

            # Validate composite-key constraints against the fetched resource.
            # Example: team looked up by integer PK must still belong to the
            # expected organization.  If any composite filter field doesn't match
            # what the API returned, treat the resource as not found so that
            # callers (e.g. state: absent with a wrong org) get a no-op.
            if composite_params:
                for param_key, param_val in composite_params.items():
                    result_val = api_result.get(param_key)
                    if result_val is None:
                        result_val = api_result.get(f"{param_key}_id")
                    param_val_cmp = self._normalize_composite_value(param_val)
                    result_val_cmp = self._normalize_composite_value(result_val)
                    if result_val_cmp != param_val_cmp:
                        raise ValueError(f"Resource {resolved_id} found but composite key {param_key}={param_val} does not match actual value {result_val}")
        else:
            if not list_op:
                raise ValueError("No LIST operation defined for this resource")
            query_params = {}
            if unique_value:
                query_params[lookup_field] = unique_value
            if composite_params:
                query_params.update(composite_params)
            requires_all_results = getattr(mixin_class, "find_list_requires_all_results", False)
            if callable(requires_all_results):
                requires_all_results = requires_all_results(find_api_data)
            if requires_all_results:
                list_result = self.search_api(
                    list_op.path,
                    query_params,
                    return_all=True,
                    max_objects=getattr(mixin_class, "find_list_max_objects", 1000),
                    service=context.service,
                )
            else:
                url = self._build_url(list_op.path, query_params=query_params, service=context.service, api_version=context.api_version)
                logger.debug("Calling GET %s to find %s=%s (query_params=%s)", url, lookup_field, unique_value, query_params)
                response = self._make_request("get", url, operation="find", resource=mixin_class.__name__)
                list_result = response.json()

            list_result = mixin_class.filter_find_results(list_result, find_api_data, lookup_field, unique_value)
            if context.service == "controller":
                mixin_class.ensure_unique_find_result(list_result, lookup_field, unique_value)
            api_result = mixin_class.select_find_result(list_result, lookup_field, unique_value)

            # Some API list endpoints return incomplete data for certain fields
            # (e.g. the routes list omits idle_timeout_seconds / request_timeout_seconds
            # even when they have been explicitly set).  When the mixin declares
            # full_resource_lookup=True, follow up with a GET-by-ID so that
            # idempotency comparisons use the complete stored resource state.
            if getattr(mixin_class, "full_resource_lookup", False) and api_result.get("id") and get_op:
                full_url = self._build_url(get_op.path.replace("{id}", str(api_result["id"])), service=context.service, api_version=context.api_version)
                logger.debug("full_resource_lookup: GET %s for complete resource data", full_url)
                full_response = self._make_request("get", full_url, operation="find", resource=mixin_class.__name__)
                if full_response.ok:
                    api_result = full_response.json()

        # REVERSE TRANSFORM: API -> Ansible
        ansible_instance = mixin_class.from_api(api_result, context)
        from dataclasses import asdict

        return asdict(ansible_instance)

    def _execute_operations(self, operations: Dict, api_data: Any, context: TransformContext, required_for: str = None, fields_to_null: set = None) -> dict:
        """
        Execute potentially multiple API endpoint operations.

        Args:
            operations: Dict of EndpointOperations
            api_data: API dataclass instance
            context: Context
            required_for: Filter operations by required_for field
            fields_to_null: Optional set of field names that must be sent as
                explicit null in the request body, even though their value in
                api_data is None.  Used to clear server-side fields that are
                incompatible with a new resource state (e.g. role/team when
                map_type changes to is_superuser).

        Returns:
            Combined API response dict
        """
        relevant_ops = {name: op for name, op in operations.items() if op.required_for is None or op.required_for == required_for}
        sorted_ops = self._sort_operations(relevant_ops)

        results = {}
        _fields_to_null = fields_to_null or set()

        for op_name in sorted_ops:
            endpoint_op = relevant_ops[op_name]

            path, request_data = build_endpoint_request(
                endpoint_op,
                api_data,
                context,
                path_values=results,
                fields_to_null=_fields_to_null,
                omit_empty_strings=True,
            )

            if not request_data:
                logger.debug("Skipping %s - no data", op_name)
                continue

            url = self._build_url(path, service=context.service, api_version=context.api_version)

            logger.debug("Calling %s %s", endpoint_op.method, url)

            try:
                retry_config = RetryConfig(max_attempts=1) if endpoint_op.method.upper() in SINGLE_ATTEMPT_METHODS else None
                response = self._make_request(
                    endpoint_op.method,
                    url,
                    operation=op_name,
                    resource=endpoint_op.path,
                    retry_config=retry_config,
                    json=request_data,
                )

                if endpoint_op.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
                    self._invalidate_resource_lookup_cache(context.service, endpoint_op.path)

            except Exception as e:
                if endpoint_op.sensitive_payload:
                    raise APIError.from_sensitive_response(e, op_name) from None
                if self._is_gateway_settings_endpoint(context.service, endpoint_op.path):
                    logger.error("Gateway settings API call failed: %s", type(e).__name__)
                    response = getattr(e, "response", None)
                    details = getattr(e, "details", None) or {}
                    status_code = getattr(e, "status_code", None) or getattr(response, "status_code", None) or details.get("status_code")
                    if status_code is not None:
                        logger.error("Gateway settings response status: %s", status_code)
                    raise
                logger.error("API call failed: %s", e)
                response = getattr(e, "response", None)
                details = getattr(e, "details", None) or {}
                status_code = getattr(response, "status_code", None) or details.get("status_code")
                if status_code is not None:
                    logger.error("Response status: %s", status_code)
                response_body = get_error_response_body(e)
                body_formatted = format_error_response_body(e)
                if body_formatted:
                    logger.error("Response body: %s", body_formatted[:500])
                    if body_formatted not in str(e):
                        if isinstance(e, APIError):
                            details = dict(e.details or {})
                            details["response_body"] = body_formatted[:500]
                            enriched_error = APIError(
                                message=f"{e.message}\nResponse body: {body_formatted}",
                                operation=e.operation,
                                resource=e.resource,
                                details=details,
                                status_code=e.status_code,
                                response_body=response_body,
                            )
                            enriched_error.retryable = e.retryable
                            raise enriched_error from e
                        if isinstance(e, PlatformError):
                            raise
                        raise ValueError(f"{e}\nResponse body: {body_formatted}") from e
                raise

            result_data = response.json() if response.content else {}
            results[op_name] = result_data

            if "id" in result_data and "id" not in results:
                results["id"] = result_data["id"]

        return results.get("create") or results.get("update") or results.get("main") or {}

    def _sort_operations(self, operations: Dict) -> list:
        """
        Sort operations by dependencies and order.

        Args:
            operations: Dict of EndpointOperations

        Returns:
            List of operation names in execution order
        """
        sorted_ops = []
        remaining = dict(operations)

        # Topological sort based on depends_on
        while remaining:
            ready = [name for name, op in remaining.items() if op.depends_on is None or op.depends_on in sorted_ops]

            if not ready:
                raise ValueError(f"Circular dependency in operations: {list(remaining.keys())}")

            ready.sort(key=lambda name: remaining[name].order)
            sorted_ops.append(ready[0])
            remaining.pop(ready[0])

        return sorted_ops

    def lookup_org_ids(self, org_names: list, service: str = "gateway") -> list:
        """
        Convert organization names to IDs.

        Args:
            org_names: List of organization names

        Returns:
            List of organization IDs
        """
        return self.lookup_organization_ids(org_names, service=service)

    def lookup_org_names(self, org_ids: list, service: str = "gateway") -> list:
        """
        Convert organization IDs to names.

        Args:
            org_ids: List of organization IDs

        Returns:
            List of organization names
        """
        return self.lookup_organization_names(org_ids, service=service)

    def manage_associations(
        self,
        base_path: str,
        resource_id: int,
        association_field: str,
        desired_items: list,
        lookup_endpoint: str,
        lookup_field: str,
        service: str = "gateway",
        extra_query_params: dict = None,
        preserve_existing: bool = False,
        check_mode: bool = False,
    ) -> bool:
        """
        Sync an association sub-endpoint (e.g. job_templates/{id}/credentials/) to desired_items.

        Generic across any resource with a list-style association sub-endpoint (credentials,
        instance_groups, etc.) -- reuse this rather than writing a new diff/associate loop per
        resource. Resolves names/IDs in desired_items via lookup_resource_id(), diffs against
        current associations, and associates/disassociates to reconcile. Set
        preserve_existing=True to retain already-associated items.
        Set check_mode=True to predict changes without modifying associations.

        Ordered association fields (see ORDERED_ASSOCIATIONS) compare sequence, not only
        membership. When order differs, existing associations are cleared and re-added in the
        requested order so Controller priority is preserved. Ordered rewrites validate that
        every replacement ID exists before detaching anything. If an associate fails after the
        list has changed, the original associations are restored in their original order.

        This read-then-write reconciliation is not atomic. Concurrent changes from another
        client can interleave with the read and individual POSTs, leaving final state different
        from desired_items.

        Intended for Pattern C action plugins (custom orchestration run(), see
        docs/02-action-plugin-pattern.md) that need post-CRUD association management beyond
        what the declarative create/update flow covers.
        """
        self.record_activity()
        resolved_names = self._lookup_resource_ids(lookup_endpoint, lookup_field, desired_items, service=service, extra_query_params=extra_query_params)

        def _resolve_id(item):
            return int(item) if str(item).isdigit() else resolved_names.get(str(item))

        # Follow pagination so associations beyond the first page aren't silently
        # treated as absent (which would re-associate them and skip disassociating
        # ones that should be removed).
        assoc_path = f"{base_path}/{resource_id}/{association_field}/"
        if not assoc_path.startswith("/api/"):
            assoc_path = f"/api/{service}/v{self.get_api_version(service)}/{assoc_path.lstrip('/')}"
        current_data = self.search_api(assoc_path, return_all=True, max_objects=100000, service=service)
        current_results = current_data.get("results", [])
        original_ids = [item["id"] for item in current_results]
        assoc_url = self._build_url(assoc_path, service=service)
        ordered = association_field in self.ORDERED_ASSOCIATIONS
        write_ops = build_association_operations(
            desired_items,
            _resolve_id,
            current_results,
            ordered=ordered,
            preserve_existing=preserve_existing,
        )
        if check_mode or not write_ops:
            return bool(write_ops)

        if ordered:
            self._ensure_association_ids_exist(lookup_endpoint, associate_target_ids(write_ops), service)

        def _post_association(operation, rid):
            try:
                response = self.session.post(assoc_url, json={"id": rid, operation: True}, timeout=self.request_timeout, verify=self.requests_verify)
                response.raise_for_status()
            except _get_requests().exceptions.HTTPError as e:
                raise ValueError(f"Failed to {operation} {association_field} ID {rid}: {e}") from e

        changed = False
        mutated = False
        try:
            for operation, rid in write_ops:
                # Mark before the write: a lost response can hide a committed change.
                mutated = True
                _post_association(operation, rid)
                changed = True
        except Exception as apply_error:
            if ordered and mutated:
                try:
                    self._restore_ordered_associations(assoc_path, association_field, original_ids, service, _post_association)
                except Exception as restore_error:
                    raise ValueError(self._format_association_restore_error(str(apply_error), association_field, restore_error)) from apply_error
            raise
        return changed

    def manage_sub_resource(self, base_path: str, resource_id: int, sub_path: str, data: Optional[dict], check_mode: bool = False) -> bool:
        """
        Manage a secondary singleton sub-endpoint (e.g. job_templates/{id}/survey_spec/).

        Generic across any resource with a singleton (non-list) sub-endpoint -- reuse this
        rather than writing bespoke get/compare/post logic per resource. data is None:
        no-op. data == {}: DELETE the sub-resource. Otherwise: GET current state, compare,
        POST only if different.
        Check mode compares current state without POST or DELETE requests.

        Intended for Pattern C action plugins (custom orchestration run(), see
        docs/02-action-plugin-pattern.md) that need post-CRUD sub-resource management beyond
        what the declarative create/update flow covers.
        """
        if data is None:
            return False
        self.record_activity()
        sub_url = self._build_url(f"{base_path}/{resource_id}/{sub_path}/")

        current_response = self.session.get(sub_url, timeout=self.request_timeout, verify=self.requests_verify)
        if data == {} and current_response.status_code == 404:
            return False
        current_response.raise_for_status()
        if current_response.json() == data:
            return False

        if data == {}:
            if check_mode:
                return True
            response = self.session.delete(sub_url, timeout=self.request_timeout, verify=self.requests_verify)
            if response.status_code == 404:
                return False
            response.raise_for_status()
            return True

        if not check_mode:
            response = self.session.post(sub_url, json=data, timeout=self.request_timeout, verify=self.requests_verify)
            response.raise_for_status()
        return True

    def copy_resource(self, module_name: str, source_name_or_id: str, new_name: str, copy_endpoint_path: str, service: str = "gateway") -> dict:
        """
        Copy a resource via its /copy/ sub-endpoint.

        Resolves source_name_or_id to an ID via a direct GET+filter against
        copy_endpoint_path (not self.execute(), since the caller may not have a fully
        populated Ansible dataclass instance at copy time), then POSTs {name: new_name}
        to {copy_endpoint_path}/{source_id}/copy/.
        """
        self.record_activity()
        if str(source_name_or_id).isdigit():
            source_id = int(source_name_or_id)
        else:
            lookup_url = self._build_url(copy_endpoint_path, query_params={"name": source_name_or_id}, service=service)
            response = self.session.get(lookup_url, timeout=self.request_timeout, verify=self.requests_verify)
            response.raise_for_status()
            results = response.json().get("results", [])
            if not results:
                raise ValueError(f"Could not find {module_name} '{source_name_or_id}' to copy from")
            source_id = results[0]["id"]

        copy_url = self._build_url(f"{copy_endpoint_path}/{source_id}/copy/", service=service)
        response = self.session.post(copy_url, json={"name": new_name}, timeout=self.request_timeout, verify=self.requests_verify)
        response.raise_for_status()
        return response.json()

    def _get_json(self, url: str, operation: str = "http_request", resource: str = "unknown") -> dict:
        """GET a URL via _make_request and return parsed JSON."""
        self.record_activity()
        response = self._make_request("get", url, operation=operation, resource=resource)
        return response.json()

    def _post_json(self, url: str, payload: dict, operation: str = "http_request", resource: str = "unknown", retry: bool = True) -> dict:
        """POST JSON and return parsed data, using an empty dictionary for empty responses."""
        self.record_activity()
        retry_config = None if retry else RetryConfig(max_attempts=1)
        response = self._make_request("post", url, operation=operation, resource=resource, json=payload, retry_config=retry_config)
        return response.json() if response.content else {}

    def post_resource(self, endpoint: str, data: dict, service: str = "gateway", retry: bool = True) -> dict:
        """POST JSON data to an API endpoint and return the response."""
        url = self._build_url(endpoint, service=service)
        extra = {} if retry else {"retry_config": RetryConfig(max_attempts=1)}
        response = self._make_request("post", url, operation="post_resource", resource="config", json=data, **extra)
        if response.status_code == 204 or not response.content:
            return {}
        return response.json()

    def delete_resource(self, endpoint: str, service: str = "gateway") -> dict:
        """DELETE an API endpoint."""
        url = self._build_url(endpoint, service=service)
        self._make_request("delete", url, operation="delete_resource", resource="config")
        return {}

    def launch_resource(self, launch_url: str, payload: dict, service: str = "gateway", retry: bool = True) -> dict:
        """POST to a launch endpoint, optionally suppressing transient retries."""
        if retry:
            return super().launch_resource(launch_url, payload, service)

        url = self._build_url(launch_url, service=service)
        response = self._make_request(
            "post",
            url,
            operation="launch_resource",
            resource="launch",
            retry_config=RetryConfig(max_attempts=1),
            json=payload,
        )
        return response.json()

    def direct_request(self, method: str, path: str, data=None, retry_config: Optional[RetryConfig] = None) -> dict:
        """Make a raw authenticated HTTP request and return parsed JSON.

        Args:
            method: HTTP method ('GET', 'POST', 'PATCH', 'DELETE', ...).
            path: API path to request.
            data: Optional JSON-serializable request body.
            retry_config: Optional per-request retry policy; pass
                RetryConfig(max_attempts=1) for non-idempotent operations
                (e.g. restart/copy) where retrying a lost response could
                double-execute the action.
        """
        self.record_activity()
        url = self._build_url(path)
        kwargs = {}
        if data is not None:
            kwargs["json"] = data
        response = self._make_request(method.upper(), url, operation="direct_request", resource=path, retry_config=retry_config, **kwargs)
        try:
            return response.json() if response.content else {}
        except Exception:
            logger.debug("direct_request: failed to parse response body for %s %s", method, path)
            return {}

    def search_api(
        self,
        endpoint: str,
        query_params: Optional[Dict] = None,
        return_all: bool = False,
        max_objects: int = 1000,
        service: str = "gateway",
    ) -> dict:
        """
        Perform a raw GET against any API endpoint and return the JSON response.

        This is the RPC entry-point used by the platform_api lookup plugin so that
        all HTTP/SSL work stays in the manager subprocess (never in a forked Ansible
        worker process), avoiding the macOS + Python 3.12 fork-safety SIGABRT.

        Args:
            endpoint: API endpoint fragment, e.g. 'applications', 'users', 'settings/ui'
            query_params: Optional key/value filter parameters
            return_all: When True, follow 'next' pagination links and collect all results
            max_objects: Safety cap; raises ValueError when return_all would exceed this
            service: API service used to resolve a relative endpoint

        Returns:
            Raw API response dict.  Components behind the gateway use two list shapes:
            - DRF style (gateway/controller/eda): {'count': N, 'results': [...],
              'next': <path>, 'previous': ...}
            - Galaxy/hub style: {'meta': {'count': N}, 'links': {'next': <path>, ...},
              'data': [...]}.
            Detail endpoints (settings/ui, etc.) are returned as-is.

        Raises:
            ValueError: When the HTTP request fails or max_objects is exceeded
        """
        query_params = normalize_query_params(query_params)

        self.record_activity()
        url = self._build_url(endpoint, service=service)
        response = self._make_request("get", url, operation="search_api", resource=endpoint, params=query_params)
        data = response.json()

        if return_all:
            if "results" in data:
                # DRF pagination: {count, next, previous, results}; 'next' is the top-level key.
                self._collect_pages(data, endpoint, max_objects, items_key="results", next_getter=lambda d: d.get("next"), total=data.get("count"))
                data["next"] = None
            elif "data" in data and isinstance(data.get("links"), dict):
                # Galaxy/hub pagination: {meta: {count}, links: {next}, data: [...]}.
                self._collect_pages(
                    data,
                    endpoint,
                    max_objects,
                    items_key="data",
                    next_getter=lambda d: (d.get("links") or {}).get("next"),
                    total=(data.get("meta") or {}).get("count"),
                )
                data["links"]["next"] = None

        return data

    def _collect_pages(self, data: dict, endpoint: str, max_objects: int, items_key: str, next_getter, total: Optional[int] = None) -> None:
        """Follow pagination 'next' links in-place, extending data[items_key] with every page.

        Args:
            data: First-page response; mutated to accumulate all items.
            endpoint: Endpoint fragment, used for error context.
            max_objects: Safety cap; raises ValueError when the total would exceed it.
            items_key: Key holding the list of objects ('results' for DRF, 'data' for hub).
            next_getter: Callable returning the relative 'next' link for a page (or None).
            total: Server-reported total count, if known; falls back to the first page size.
        """
        if total is None:
            total = len(data[items_key])
        if total > max_objects:
            raise ValueError("Endpoint '%s' returned %d objects which exceeds max_objects=%d" % (endpoint, total, max_objects))
        next_url = next_getter(data)
        while next_url:
            # AAP components return 'next' as a relative path (e.g. '/api/controller/v2/job_templates/?page=2').
            # Resolve it against base_url so session.get() receives an absolute URL.
            absolute_next_url = urljoin(self.base_url, next_url)
            next_resp = self._make_request("get", absolute_next_url, operation="search_api_paginate", resource=endpoint)
            next_data = next_resp.json()
            data[items_key].extend(next_data.get(items_key, []))
            # Guard against a stale/wrong server count or a cyclic 'next' link: bound the
            # accumulated results independently of the first-page count check above.
            if len(data[items_key]) > max_objects:
                raise ValueError("Endpoint '%s' returned more than max_objects=%d objects while paginating" % (endpoint, max_objects))
            next_url = next_getter(next_data)

    def shutdown(self) -> dict:
        """
        Gracefully shutdown the manager service.

        This method:
        - Closes the HTTP session
        - Cleans up resources
        - Signals the manager process to exit

        Returns:
            dict with shutdown status
        """
        with self._shutdown_lock:
            if self._shutdown_requested:
                logger.debug("Shutdown already requested")
                return {"status": "already_shutdown"}

            self._shutdown_requested = True
            logger.info("Shutdown requested for PlatformService")

        try:
            if hasattr(self, "session") and self.session:
                self.session.close()
        except Exception as e:
            logger.warning("Error closing HTTP session: %s", e)

        try:
            self.cache.clear()
        except Exception as e:
            logger.warning("Error clearing cache: %s", e)

        logger.info("PlatformService shutdown complete")
        return {"status": "shutdown", "message": "Manager service shut down gracefully"}


class PlatformManager(ThreadingMixIn, BaseManager):
    """
    Custom Manager for sharing PlatformService across processes.

    Uses ThreadingMixIn to handle concurrent client connections.
    """

    daemon_threads = True

    @staticmethod
    def register_shutdown_method(service):
        """Register shutdown method with manager."""
        PlatformManager.register("shutdown", callable=service.shutdown)
