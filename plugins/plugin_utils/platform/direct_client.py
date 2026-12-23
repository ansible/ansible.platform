"""Direct HTTP Client - Standard connection mode.

This module provides a direct HTTP client for standard mode (default).
It uses Ansible's module_utils.urls.Request (same as current collection)
without a persistent manager process, but shares all the same layers
(version detection, error handling, credential management, CRUD operations).
"""

import base64
import json
import logging
import re
import threading
import traceback
from typing import Any, Dict, Optional
from urllib.parse import urljoin, urlparse

from ansible.module_utils.six.moves.http_cookiejar import CookieJar
from ansible.module_utils.six.moves.urllib.error import HTTPError, URLError

# Use Ansible's HTTP client instead of requests library for better worker process compatibility
from ansible.module_utils.urls import ConnectionError as AnsibleConnectionError
from ansible.module_utils.urls import Request, SSLValidationError

from .associations import associate_target_ids, build_association_operations
from .base_client import BaseAPIClient
from .config import GatewayConfig
from .credential_manager import get_credential_manager
from .exceptions import APIError, AuthenticationError, format_error_response_body
from .idempotency import canonical_json_object
from .query_params import normalize_query_params
from .retry import SINGLE_ATTEMPT_METHODS, RetryConfig, retry_on_failure
from .types import TransformContext, build_endpoint_request, should_omit_empty_update_string

logger = logging.getLogger(__name__)


class DirectHTTPClient(BaseAPIClient):
    """
    Direct HTTP client for standard connection mode.

    This is the default connection mode. It uses direct HTTP requests
    without a persistent manager process. Each task creates its own
    session, authenticates, and makes requests directly.

    All shared layers are used:
    - Version detection (APIVersionRegistry, DynamicClassLoader)
    - Error taxonomy (exceptions.py, retry.py)
    - Credential management (credential_manager.py)
    - CRUD operations (transform mixins, endpoint operations)
    - Optimizations (caching, lookup helpers)
    """

    def __init__(self, config: GatewayConfig):
        """
        Initialize direct HTTP client.

        Args:
            config: Gateway configuration
        """
        super().__init__(config)

        # Initialize credential manager and store credentials securely
        self.credential_manager = get_credential_manager()
        self.credential_store = self.credential_manager.get_or_create_store(
            gateway_url=self.base_url,
            username=config.username,
            password=config.password,
            oauth_token=config.oauth_token,
            process_id=str(id(self)),  # Use object ID as process identifier
        )

        # Store namespace ID for credential operations
        self.namespace_id = self.credential_store.namespace.namespace_id

        # Get credentials from store (they're stored securely there)
        self.username, self.password, self.oauth_token = self.credential_store.get_auth_credentials()

        # Initialize session using Ansible's Request (like current collection)
        # This is more compatible with Ansible worker processes
        tls_kwargs = self._ansible_tls_kwargs()
        self.session = Request(
            cookies=CookieJar(),
            validate_certs=tls_kwargs["validate_certs"],
            ca_path=tls_kwargs["ca_path"],
            timeout=self.request_timeout,
        )
        self.session.headers.update({"User-Agent": "Ansible Platform Collection", "Accept": "application/json", "Content-Type": "application/json"})

        # Track authentication state
        self._auth_lock = threading.Lock()
        self._last_auth_error = None

        # Performance counters
        self._http_request_count = 0
        self._tls_handshake_count = 1  # 1 handshake when session is created (HTTPS)
        self._lock = threading.Lock()

        self.retry_config = RetryConfig.from_gateway_config(config) if config.has_retry_settings else None

        # Defer authentication and version detection until first request
        # This prevents HTTP requests during worker process initialization
        self._authenticated = False
        logger.info("DirectHTTPClient: Initialized (authentication deferred until first request)")

    def _detect_api_version(self) -> str:
        """
        Detect API version dynamically by querying the live Gateway.

        Detection order:
          1. GET /api/gateway/v1/ping/ — read X-API-Version response header.
             If the ping returns 200 with no header, the /v1/ path is reachable
             so v1 is confirmed.  The JSON body is NOT parsed: the "version"
             field on this endpoint contains the *product* version (e.g. "2.6"
             for AAP Gateway 2.6.x), not the API version.
          2. If the ping endpoint returns non-2xx (older servers without that
             endpoint), fall back to GET /api/gateway/ and parse its
             X-API-Version header or ``current_version`` field.

        If all tiers fail, default to ``'1'``.  Never fall back to
        get_latest_version() — a collection that ships v2 must not assume
        the server supports v2.
        """
        logger.info("DirectHTTPClient: Detecting API version dynamically from platform...")

        supported = self.registry.get_supported_versions("gateway")

        def _hdr_version(resp) -> str:
            """Extract API version from X-API-Version header; return '' if absent."""
            headers = getattr(resp, "headers", {})
            raw = (headers.get("X-API-Version", "") if hasattr(headers, "get") else "").lstrip("v")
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
            logger.debug("DirectHTTPClient: version detection tier-1 %s", ping_url)
            response = self.session.open(
                "GET",
                ping_url,
                timeout=self.request_timeout,
                **self._ansible_tls_kwargs(),
            )

            # Only trust the X-API-Version header from the ping endpoint.
            # The JSON body "version" field is the *product* version
            # (e.g. "2.6" for AAP Gateway 2.6.x), NOT the API version.
            # Parsing it would map "2.6" -> major "2" and select the wrong
            # API version on a server that only serves v1 paths.
            v = _hdr_version(response)
            if v:
                logger.info("DirectHTTPClient: API version locked in (tier-1 header): v%s", v)
                return v

            # Ping at /api/gateway/v1/ping/ succeeded but no X-API-Version header.
            # Successfully reaching the /v1/ path confirms API v1 is available.
            logger.info("DirectHTTPClient: tier-1 ping succeeded, no X-API-Version header — v1 confirmed")
            if "1" in supported:
                return "1"

        except Exception as e:
            logger.debug("DirectHTTPClient: tier-1 ping failed (%s) — trying tier-2", e)

        # ── Tier 2: /api/gateway/ (all v1 servers expose this) ────────────
        try:
            root_url = f"{self.base_url.rstrip('/')}/api/gateway/"
            logger.debug("DirectHTTPClient: version detection tier-2 %s", root_url)
            response = self.session.open(
                "GET",
                root_url,
                timeout=self.request_timeout,
                **self._ansible_tls_kwargs(),
            )

            v = _hdr_version(response)
            if v:
                logger.info("DirectHTTPClient: API version locked in (tier-2 header): v%s", v)
                return v

            try:
                body_bytes = response.read()
                body = json.loads(body_bytes) if body_bytes else {}
                if "current_version" in body:
                    m = re.search(r"/v(\d+(?:\.\d+)?)/?$", str(body["current_version"]))
                    raw = m.group(1) if m else str(body["current_version"]).lstrip("v")
                    if raw in supported:
                        logger.info("DirectHTTPClient: API version locked in (tier-2 body): v%s", raw)
                        return raw
                    major = raw.split(".")[0]
                    if major in supported:
                        logger.info("DirectHTTPClient: API version locked in (tier-2 body major): v%s", major)
                        return major
                # NOTE: "version" and "available_versions" are intentionally NOT
                # parsed — "version" is the product version; "available_versions"
                # lists routing, not collection endpoint compatibility.
            except Exception as exc:
                logger.debug("DirectHTTPClient: tier-2 body parse error: %s", exc)

        except Exception as e:
            logger.warning("DirectHTTPClient: tier-2 detection failed (%s)", e)

        # ── Tier 3: raise so get_api_version() returns uncached fallback ──
        if not supported:
            raise RuntimeError("CRITICAL: No API versions discovered in the collection's api/ directory!")
        raise RuntimeError("DirectHTTPClient: all gateway version detection tiers failed")

    def _probe_service_root(self, service):
        root_url = f"{self.base_url.rstrip('/')}/api/{service}/"
        logger.debug("DirectHTTPClient: probing service version at %s", root_url)
        response = self.session.open(
            "GET",
            root_url,
            timeout=self.request_timeout,
            **self._ansible_tls_kwargs(),
        )
        headers = getattr(response, "headers", {})
        if not hasattr(headers, "get"):
            headers = {}
        body = None
        content_type = headers.get("Content-Type", "") if headers else ""
        if content_type.startswith("application/json"):
            body_bytes = response.read()
            if body_bytes:
                body = json.loads(body_bytes)
        return headers, body

    def _authenticate(self) -> None:
        """
        Set authentication headers in session (no test request).

        This just configures the session with auth headers.
        Authentication will be validated when actual API calls are made.

        Raises:
            AuthenticationError: If no credentials provided
        """
        with self._auth_lock:
            # Get fresh credentials from store
            username, password, oauth_token = self.credential_store.get_auth_credentials()

            if oauth_token:
                # OAuth token authentication - just set header
                header = {"Authorization": f"Bearer {oauth_token}"}
                self.session.headers.update(header)
                self._last_auth_error = None
                logger.info("DirectHTTPClient: OAuth token configured")
            elif username and password:
                # Basic authentication - just set header
                basic_str = base64.b64encode(f"{username}:{password}".encode("ascii"))
                header = {"Authorization": f"Basic {basic_str.decode('ascii')}"}
                self.session.headers.update(header)
                self._last_auth_error = None
                logger.info("DirectHTTPClient: Basic auth configured")
            else:
                raise AuthenticationError(message="No authentication credentials provided", operation="authenticate", resource="auth", details={})

    def _make_request(
        self,
        method: str,
        url: str,
        operation: str = "http_request",
        resource: str = "unknown",
        retry_config: Optional[RetryConfig] = None,
        **kwargs,
    ):
        """Send a request, applying the configured policy to eligible methods."""
        policy = retry_config if retry_config is not None else self.retry_config
        send = self._request_with_auth_recovery
        if policy is not None and policy.max_attempts > 1 and method.upper() not in SINGLE_ATTEMPT_METHODS:
            network_errors = (AnsibleConnectionError, ConnectionError, TimeoutError, URLError)
            send = retry_on_failure(config=policy, retryable_exceptions=network_errors)(send)
        return send(method, url, operation=operation, resource=resource, **kwargs)

    def _request_with_auth_recovery(
        self, method: str, url: str, operation: str = "http_request", resource: str = "unknown", *, sensitive_payload: bool = False, **kwargs
    ):
        """
        Send one HTTP request with authentication recovery for a 401.

        Args:
            method: HTTP method ('get', 'post', 'put', 'patch', 'delete')
            url: Request URL
            operation: Operation name for error context
            resource: Resource type for error context
            sensitive_payload: Suppress raw exception details for protected requests.
            **kwargs: Additional arguments for requests method

        Returns:
            Response object

        Raises:
            PlatformError: Classified platform error
        """
        # Set default timeout and verify_ssl if not provided
        request_kwargs = kwargs.copy()
        timeout = request_kwargs.pop("timeout", self.request_timeout)
        verify = request_kwargs.pop("verify", self.requests_verify)
        tls_kwargs = self._ansible_tls_kwargs(verify)

        # Prepare data for JSON requests
        data = None
        if "json" in request_kwargs:
            data = json.dumps(request_kwargs.pop("json"))
        elif "data" in request_kwargs:
            data = request_kwargs.pop("data")

        # Parse URL (Ansible's Request.open() expects a parsed URL or string)
        if isinstance(url, str):
            parsed_url = urlparse(url)
        else:
            parsed_url = url

        try:
            # Use Ansible's Request.open() - this is compatible with Ansible worker processes
            # Single connection per task - no persistence, just like current collection
            logger.info("DirectHTTPClient: Making %s request to %s", method.upper(), url)

            # Ensure session is properly initialized
            if not hasattr(self.session, "open"):
                raise RuntimeError("Session does not have 'open' method. Session type: %s" % type(self.session))

            # Get URL string - Ansible's Request.open() accepts string URLs
            # Use geturl() if it's a ParseResult, otherwise use the string directly
            if hasattr(parsed_url, "geturl"):
                url_str = parsed_url.geturl()
            else:
                url_str = str(url)

            logger.info("DirectHTTPClient: Calling session.open() with method=%s, url=%s", method.upper(), url_str)
            logger.info("DirectHTTPClient: Session type: %s", type(self.session))
            logger.info("DirectHTTPClient: Session has open method: %s", hasattr(self.session, "open"))

            # Ansible's Request.open() makes the HTTP request
            # This is the same approach used by current ansible.platform collection
            # Wrap in try-except to catch any exceptions before worker crashes
            try:
                response = self.session.open(
                    method.upper(),
                    url_str,
                    timeout=timeout,
                    follow_redirects=True,
                    data=data,
                    **tls_kwargs,
                )
                status = getattr(response, "status", getattr(response, "code", "unknown"))
                logger.info("DirectHTTPClient: Response received: status=%s", status)
            except BaseException as open_err:
                # Catch ALL exceptions including SystemExit, KeyboardInterrupt, etc.
                if resource == "settings":
                    logger.error("DirectHTTPClient: settings request failed: %s", type(open_err).__name__)
                elif not sensitive_payload:
                    logger.error("DirectHTTPClient: session.open() raised exception: %s: %s", type(open_err).__name__, open_err)
                    logger.error("DirectHTTPClient: session.open() traceback: %s", traceback.format_exc())
                # Re-raise to let upper-level handlers deal with it
                raise
        except SSLValidationError as ssl_err:
            if resource == "settings":
                logger.error("DirectHTTPClient: settings request failed: %s", type(ssl_err).__name__)
            elif not sensitive_payload:
                logger.error("DirectHTTPClient: SSL validation error: %s", ssl_err)
            raise
        except AnsibleConnectionError as con_err:
            if resource == "settings":
                logger.error("DirectHTTPClient: settings request failed: %s", type(con_err).__name__)
            elif not sensitive_payload:
                logger.error("DirectHTTPClient: Connection error: %s", con_err)
            raise
        except HTTPError as he:
            # Ansible's Request.open() raises HTTPError for 4xx/5xx responses
            status = he.code

            # Handle 401 separately (authentication recovery)
            if status == 401:
                # Try to recover authentication
                if self._handle_auth_error(he):
                    # Retry the request after re-authentication
                    try:
                        response = self.session.open(
                            method.upper(),
                            parsed_url.geturl() if hasattr(parsed_url, "geturl") else str(url),
                            timeout=timeout,
                            follow_redirects=True,
                            data=data,
                            **tls_kwargs,
                        )
                        # Success - return the response
                        return response
                    except HTTPError as he2:
                        if he2.code == 401:
                            # Still 401 after recovery attempt
                            try:
                                response_body = he2.read() if hasattr(he2, "read") else str(he2)
                            except Exception:
                                response_body = str(he2)
                            raise AuthenticationError(
                                message=f"Authentication failed: HTTP {he2.code}",
                                operation=operation,
                                resource=resource,
                                details={"status_code": he2.code, "url": url, "response_body": response_body[:500]},
                            )
                        he = he2
                else:
                    # Authentication recovery failed
                    try:
                        response_body = he.read() if hasattr(he, "read") else str(he)
                    except Exception:
                        response_body = str(he)
                    raise AuthenticationError(
                        message=f"Authentication failed: HTTP {he.code}",
                        operation=operation,
                        resource=resource,
                        details={"status_code": he.code, "url": url, "response_body": response_body[:500]},
                    )

            # For other HTTP errors, raise appropriate exception
            try:
                response_body = he.read() if hasattr(he, "read") else ""
            except Exception:
                response_body = ""
            raise APIError(
                message=f"API request failed: HTTP {he.code}",
                operation=operation,
                resource=resource,
                details={"status_code": he.code, "url": url, "response_body": response_body[:500]},
                status_code=he.code,
                response_body=response_body,
            )
        except Exception as e:
            if resource == "settings":
                logger.error("DirectHTTPClient: settings request failed: %s", type(e).__name__)
            elif not sensitive_payload:
                logger.error("DirectHTTPClient: HTTP request failed: %s", e)
                logger.error("DirectHTTPClient: Traceback: %s", traceback.format_exc())
            raise

        # Success - return the response
        return response

    def _handle_auth_error(self, response) -> bool:
        """
        Handle authentication error (401) and attempt recovery.

        Args:
            response: HTTPError with 401 status (from Ansible's Request.open())

        Returns:
            True if authentication was recovered, False otherwise
        """
        # Check if it's an HTTPError with 401 status
        if hasattr(response, "code"):
            status = response.code
        elif hasattr(response, "status"):
            status = response.status
        else:
            return False

        if status != 401:
            return False

        logger.warning("Received 401 Unauthorized, attempting to recover authentication")

        # Try token refresh first (if using OAuth)
        creds = self.credential_store.get_auth_credentials()
        oauth_token = creds[2] if len(creds) > 2 else None
        if oauth_token:
            if self._refresh_token():
                return True

        # Fall back to re-authentication
        if self._re_authenticate():
            return True

        logger.error("Failed to recover authentication")
        return False

    def _refresh_token(self) -> bool:
        """
        Refresh OAuth token if expired.

        Returns:
            True if token was refreshed, False otherwise
        """
        # TODO: Implement token refresh logic
        # This would check if token is expired and refresh it
        return False

    def _re_authenticate(self) -> bool:
        """
        Re-authenticate with stored credentials.

        Returns:
            True if re-authentication succeeded, False otherwise
        """
        try:
            self._authenticate()
            return True
        except Exception as e:
            logger.error("Re-authentication failed: %s", e)
            return False

    def _build_url(self, endpoint: str, query_params: Optional[Dict] = None, *, service: str = None, api_version: str = None) -> str:
        """
        Build full URL from endpoint.

        Args:
            endpoint: API endpoint (e.g., '/api/gateway/v1/users/')
            query_params: Optional query parameters
            service: Service name for relative-path prefix (default: gateway)
            api_version: API version for relative-path prefix

        Returns:
            Full URL
        """
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        if not endpoint.startswith("/api/"):
            svc = service or "gateway"
            ver = api_version or self.get_api_version(svc)
            endpoint = f"/api/{svc}/v{ver}{endpoint}"

        url = f"{self.base_url}{endpoint}"

        if query_params:
            from urllib.parse import urlencode

            url = f"{url}?{urlencode(normalize_query_params(query_params), doseq=True)}"

        return url

    def _resource_lookup_cache_key(self, service: str, endpoint: str, lookup_field: str, lookup_value: str, extra_query_params: dict = None) -> str:
        """Preserve the direct client's resource-lookup cache key format."""
        return "lookup:" + super()._resource_lookup_cache_key(service, endpoint, lookup_field, lookup_value, extra_query_params)

    def _prepare_resource_lookup(self, service: str) -> None:
        """Set the Gateway API version header used by direct requests."""
        if "X-API-Version" not in (self.session.headers or {}):
            gateway_version = self.get_api_version("gateway")
            self.session.headers.update({"X-API-Version": str(gateway_version)})

    def _ensure_authenticated(self) -> None:
        """Lazy-authenticate, for SDK methods that may be called before execute()."""
        if not self._authenticated:
            self._authenticate()
            self._authenticated = True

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
        self._ensure_authenticated()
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
                self._make_request("POST", assoc_url, operation=operation, resource=association_field, json={"id": rid, operation: True})
            except APIError as e:
                details = {**e.details, "association_id": rid}
                raise APIError(
                    message=f"Failed to {operation} {association_field} ID {rid}: {e.message}",
                    operation=e.operation,
                    resource=e.resource,
                    details=details,
                    status_code=e.status_code,
                    response_body=e.response_body,
                ) from e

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
                    message = self._format_association_restore_error(str(apply_error), association_field, restore_error)
                    if isinstance(apply_error, APIError):
                        raise APIError(
                            message=message,
                            operation=apply_error.operation,
                            resource=apply_error.resource,
                            details={**apply_error.details, "restore_error": str(restore_error)},
                            status_code=apply_error.status_code,
                            response_body=apply_error.response_body,
                        ) from apply_error
                    raise RuntimeError(message) from apply_error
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
        self._ensure_authenticated()
        sub_url = self._build_url(f"{base_path}/{resource_id}/{sub_path}/")

        try:
            response = self._make_request("GET", sub_url, operation="get_sub_resource", resource=sub_path)
        except (APIError, HTTPError) as err:
            status = err.status_code if isinstance(err, APIError) else err.code
            if data == {} and status == 404:
                return False
            raise
        current = json.loads(response.read())
        if current == data:
            return False

        if data == {}:
            if check_mode:
                return True
            try:
                self._make_request("DELETE", sub_url, operation="delete_sub_resource", resource=sub_path)
            except APIError as err:
                # _make_request translates HTTPError responses into APIError.
                if err.status_code == 404:
                    return False
                raise
            except HTTPError as he:
                # Retain handling for callers that surface Request.open() errors directly.
                if he.code == 404:
                    return False
                raise
            return True

        if not check_mode:
            self._make_request("POST", sub_url, operation="update_sub_resource", resource=sub_path, json=data)
        return True

    def copy_resource(self, module_name: str, source_name_or_id: str, new_name: str, copy_endpoint_path: str, service: str = "gateway") -> dict:
        """
        Copy a resource via its /copy/ sub-endpoint.

        Resolves source_name_or_id to an ID via a direct GET+filter against
        copy_endpoint_path (not self.execute(), since the caller may not have a fully
        populated Ansible dataclass instance at copy time), then POSTs {name: new_name}
        to {copy_endpoint_path}/{source_id}/copy/.
        """
        self._ensure_authenticated()
        if str(source_name_or_id).isdigit():
            source_id = int(source_name_or_id)
        else:
            lookup_url = self._build_url(copy_endpoint_path, {"name": source_name_or_id}, service=service)
            response = self._make_request("GET", lookup_url, operation="lookup", resource=module_name)
            response_body = response.read()
            results = json.loads(response_body).get("results", []) if response_body else []
            if not results:
                raise ValueError(f"Could not find {module_name} '{source_name_or_id}' to copy from")
            source_id = results[0]["id"]

        copy_url = self._build_url(f"{copy_endpoint_path}/{source_id}/copy/", service=service)
        response = self._make_request("POST", copy_url, operation="copy_resource", resource=module_name, json={"name": new_name})
        return json.loads(response.read())

    def _get_json(self, url: str, operation: str = "http_request", resource: str = "unknown") -> dict:
        """GET a URL via _make_request and return parsed JSON."""
        self._ensure_authenticated()
        response = self._make_request("GET", url, operation=operation, resource=resource)
        return json.loads(response.read())

    def _post_json(self, url: str, payload: dict, operation: str = "http_request", resource: str = "unknown", retry: bool = True) -> dict:
        """POST JSON via _make_request and return parsed JSON.

        Empty successful responses are represented as an empty dictionary.
        POSTs use a single attempt on transient failures.
        """
        self._ensure_authenticated()
        response = self._make_request("POST", url, operation=operation, resource=resource, json=payload)
        body = response.read()
        if not body:
            return {}
        return json.loads(body)

    def post_resource(self, endpoint: str, data: dict, service: str = "gateway", retry: bool = True) -> dict:
        """POST JSON data to an API endpoint and return the response."""
        self._ensure_authenticated()
        url = self._build_url(endpoint, service=service)
        response = self._make_request("POST", url, operation="post_resource", resource="config", json=data)
        body = response.read()
        if not body:
            return {}
        return json.loads(body)

    def delete_resource(self, endpoint: str, service: str = "gateway") -> dict:
        """DELETE an API endpoint."""
        self._ensure_authenticated()
        url = self._build_url(endpoint, service=service)
        self._make_request("DELETE", url, operation="delete_resource", resource="config")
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

        Mirrors PlatformService.search_api() so action plugins can use the
        same call regardless of connection mode (persistent manager vs direct).

        Accepts full API paths (e.g. ``/api/eda/v1/projects/``) which bypass
        the Gateway prefix, or short endpoint names (e.g. ``organizations``)
        which are auto-prefixed with ``/api/gateway/v{version}/``.

        Args:
            endpoint: API endpoint path or short name
            query_params: Optional key/value filter parameters
            return_all: When True, follow 'next' pagination links
            max_objects: Safety cap when return_all is True
            service: API service used to resolve a relative endpoint

        Returns:
            Raw API response dict.
        """
        query_params = normalize_query_params(query_params)

        # Lazy initialization
        if not self._authenticated:
            try:
                self._authenticate()
                self._authenticated = True
            except Exception:
                raise

        # Detect API version if not done yet
        if self.api_version is None:
            try:
                self.api_version = self._detect_api_version()
            except Exception:
                self.api_version = "1"
            self.session.headers.update({"X-API-Version": str(self.api_version)})

        if not endpoint.startswith("/api/") and not endpoint.endswith("/"):
            endpoint = f"{endpoint}/"
        url = self._build_url(endpoint, query_params, service=service)
        request_path = urlparse(url).path
        request_service = request_path.split("/", maxsplit=3)[2] if request_path.startswith("/api/") else service
        resource = "settings" if self._is_gateway_settings_endpoint(request_service, request_path) else endpoint
        response = self._make_request("GET", url, operation="search", resource=resource)
        response_body = response.read()
        response_data = json.loads(response_body) if response_body else {}

        if not return_all:
            return response_data

        # Pagination: follow 'next' links
        all_results = list(response_data.get("results", []))
        total = response_data.get("count", len(all_results))
        if total > max_objects or len(all_results) > max_objects:
            raise ValueError("Endpoint '%s' returned more than max_objects=%d objects" % (endpoint, max_objects))

        while response_data.get("next"):
            # AAP components may return pagination links as relative paths.
            # Request.open() requires an absolute URL, so resolve against the gateway.
            next_url = urljoin(self.base_url, response_data["next"])
            next_path = urlparse(next_url).path
            next_service = next_path.split("/", maxsplit=3)[2] if next_path.startswith("/api/") else service
            next_resource = "settings" if self._is_gateway_settings_endpoint(next_service, next_path) else endpoint
            response = self._make_request("GET", next_url, operation="search", resource=next_resource)
            response_body = response.read()
            response_data = json.loads(response_body) if response_body else {}
            all_results.extend(response_data.get("results", []))
            if len(all_results) > max_objects:
                raise ValueError("Endpoint '%s' returned more than max_objects=%d objects while paginating" % (endpoint, max_objects))

        response_data["results"] = all_results
        return response_data

    def execute(self, operation: str, module_name: str, ansible_data_dict=None, **kwargs) -> dict:
        """
        Execute a generic operation on any resource.

        This is the main entry point called by action plugins.
        Uses the same shared CRUD logic as PlatformService.

        Args:
        operation: Operation type ('create', 'update', 'delete', 'find', or mixin-supported 'resolve')
            module_name: Module name (e.g., 'user', 'organization')
            ansible_data_dict: Ansible dataclass or dict
        kwargs: Optional alias: ansible_data (matches ManagerRPCClient API)

        Returns:
            Result as dict (Ansible format) with timing information

        Raises:
            ValueError: If operation is unknown or execution fails
        """
        from dataclasses import asdict, is_dataclass

        # Support callers that pass ansible_data= as a keyword argument.
        if ansible_data_dict is None and "ansible_data" in kwargs:
            ansible_data_dict = kwargs.get("ansible_data")

        # Convert to dict if dataclass (for consistency with ManagerRPCClient)
        if is_dataclass(ansible_data_dict):
            ansible_data_dict = asdict(ansible_data_dict)
        # else: already a dict

        logger.info("Executing %s on %s", operation, module_name)

        # Lazy initialization: Authenticate on first request
        if not self._authenticated:
            try:
                self._authenticate()
                self._authenticated = True
                logger.info("DirectHTTPClient: Authentication successful")
            except Exception as e:
                logger.error("DirectHTTPClient: Authentication failed: %s", e)
                self._last_auth_error = e
                raise

        # Resolve this module's service and detect its API version lazily
        service = self.registry.get_service_for_module(module_name)
        if not service:
            raise ValueError(f"Module '{module_name}' not found in any service")
        service_version = self.get_api_version(service)

        # Ensure gateway version header is set (for gateway auth/routing)
        if "X-API-Version" not in (self.session.headers or {}):
            gw_version = self.get_api_version("gateway")
            self.session.headers.update({"X-API-Version": str(gw_version)})

        # Load version-appropriate classes (shared layer)
        AnsibleClass, APIClass, MixinClass = self.loader.load_classes_for_module(module_name, service_version)
        ansible_data_dict = dict(ansible_data_dict)
        # Pop action-only flags before building the resource dataclass.
        explicit_null_fields = frozenset(ansible_data_dict.pop("_platform_explicit_nulls", ()))
        include_nulls = ansible_data_dict.pop("_platform_enforced", False)
        force_update = ansible_data_dict.pop("_platform_force_update", False)
        check_mode = ansible_data_dict.pop("_platform_check_mode", False)
        find_by_name = ansible_data_dict.pop("_platform_find_by_name", False)
        if not isinstance(check_mode, bool):
            raise ValueError("_platform_check_mode must be a boolean")

        # Reconstruct Ansible dataclass
        ansible_instance = AnsibleClass(**ansible_data_dict)

        # Build transformation context (using dataclass for type safety)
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

        # Execute operation (shared CRUD logic)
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

        except Exception as e:
            error_detail = type(e).__name__ if module_name == "settings" else e
            logger.error("Operation %s on %s failed: %s", operation, module_name, error_detail)
            raise

    # CRUD operation methods (shared logic - same as PlatformService)
    # These will be extracted to a shared module later, but for now
    # we'll duplicate them here to get standard mode working

    def _create_resource(self, ansible_data: Any, mixin_class: type, context: TransformContext) -> dict:
        """Create resource with transformation."""
        # FORWARD TRANSFORM: Ansible -> API
        logger.info("DirectHTTPClient: Forward transform for %s", mixin_class.__name__)
        api_data = mixin_class.from_ansible_data(ansible_data, context)
        # Get endpoint operations from mixin
        operations = self._create_update_endpoint_operations(mixin_class, ansible_data)
        logger.info("DirectHTTPClient: Operations for %s: %s", mixin_class.__name__, operations)
        # Execute operations (potentially multi-endpoint)
        api_result = self._execute_operations(operations, api_data, context, required_for="create")

        # REVERSE TRANSFORM: API -> Ansible
        if api_result:
            # from_api returns AnsibleUser dataclass
            ansible_instance = mixin_class.from_api(api_result, context)
            from dataclasses import asdict

            ansible_result = asdict(ansible_instance)
            ansible_result["changed"] = True
            return ansible_result

        return {"changed": True}

    def _update_resource(self, ansible_data: Any, mixin_class: type, context: TransformContext) -> dict:
        """Update resource with transformation."""
        # Get the resource ID (not required for singleton resources)
        resource_id = getattr(ansible_data, "id", None)
        is_singleton = getattr(mixin_class, "is_singleton", False)
        if not resource_id and not is_singleton:
            raise ValueError("Resource ID required for update operation")

        # Fetch current state for comparison
        try:
            current_data = self._find_resource(ansible_data, mixin_class, context)
        except Exception:
            current_data = {}

        # FORWARD TRANSFORM: Ansible -> API
        api_data = mixin_class.from_ansible_data(ansible_data, context)

        # Get endpoint operations from mixin
        operations = self._create_update_endpoint_operations(mixin_class, ansible_data)
        update_op = operations.get("update")
        missing_required_fields = []
        if update_op:
            for field in update_op.required_fields:
                current_value = current_data.get(field) if current_data else None
                if current_data and hasattr(mixin_class, "get_update_value_from_current_data"):
                    current_value = mixin_class.get_update_value_from_current_data(field, current_data)
                if getattr(api_data, field, None) is None:
                    if current_value is None:
                        missing_required_fields.append(field)
                    else:
                        setattr(api_data, field, current_value)
        if missing_required_fields:
            missing = ", ".join(sorted(missing_required_fields))
            raise ValueError("Cannot update resource: required update field(s) unavailable from task and current resource data: %s" % missing)

        fields_to_null = set(context.explicit_null_fields)
        if hasattr(mixin_class, "get_fields_to_null_for_update"):
            candidate_fields = mixin_class.get_fields_to_null_for_update(api_data, context)
            fields_to_null.update(field for field in candidate_fields if getattr(api_data, field, None) is None)

        # Pre-PATCH idempotency check: compare only the fields we'd update.
        # Timestamps (modified, created, url) change on every PATCH so they
        # must be excluded from the comparison.
        _skip_for_idempotency = {"modified", "created", "url", "state"}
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
                current_values[f] is None
                or (
                    canonical_json_object(current_values[f]) != canonical_json_object(would_update[f])
                    if f in json_object_fields
                    else str(current_values[f]) != str(would_update[f])
                )
                for f in would_update
                if f not in _skip_for_idempotency
                # Skip encrypted/write-only fields: the API returns "$encrypted$"
                # as a placeholder for hashed values (passwords, secrets). These
                # can never be meaningfully compared to the plaintext desired value,
                # so we always treat them as already correct and skip the PATCH for
                # that field — same logic as AAPModule.fields_could_be_same().
                and current_values[f] != "$encrypted$"
            )
            if not needs_update:
                needs_update = any(current_values[field] is not None for field in fields_to_null)
            if not needs_update:
                # Nothing to change — return current state with changed=False
                result = dict(current_data)
                result["changed"] = False
                return result

        # Execute update operation
        api_result = self._execute_operations(operations, api_data, context, required_for="update", fields_to_null=fields_to_null)
        api_result = self._complete_update_response(api_result, resource_id, mixin_class, context)

        # REVERSE TRANSFORM: API -> Ansible
        if api_result:
            # from_api returns AnsibleUser dataclass
            ansible_instance = mixin_class.from_api(api_result, context)
            from dataclasses import asdict

            ansible_result = asdict(ansible_instance)
            # We actually sent a PATCH so this is a real change
            ansible_result["changed"] = True
            return ansible_result

        return {"changed": False}

    def _delete_resource(self, ansible_data: Any, mixin_class: type, context: TransformContext) -> dict:
        """Delete resource."""
        # Get the resource ID
        resource_id = getattr(ansible_data, "id", None)
        if not resource_id or (isinstance(resource_id, str) and not str(resource_id).strip()):
            raise ValueError("Resource ID required for delete operation")

        # Get endpoint operations from mixin
        operations = mixin_class.get_endpoint_operations()
        delete_op = operations.get("delete")

        if not delete_op:
            raise ValueError(f"Delete operation not defined for {mixin_class.__name__}")

        # Build URL
        url = self._build_url(delete_op.path.format(id=resource_id), service=context.service, api_version=context.api_version)

        # DELETE is idempotent for state=absent: a resource removed between
        # lookup and deletion (or already absent by ID) is a no-op.
        try:
            self._make_request(delete_op.method, url, operation="delete", resource=mixin_class.__name__)
        except (APIError, HTTPError) as exc:
            status_code = exc.status_code if isinstance(exc, APIError) else exc.code
            if status_code != 404:
                raise
            self._invalidate_resource_lookup_cache(context.service, delete_op.path)
            return {"changed": False, "id": resource_id}

        self._invalidate_resource_lookup_cache(context.service, delete_op.path)

        return {"changed": True, "id": resource_id}

    def _find_resource(self, ansible_data: Any, mixin_class: type, context: TransformContext) -> dict:
        """Find resource by lookup field.

        Supports three modes:
        1. Singleton (mixin.is_singleton=True): GET the fixed endpoint path directly
        2. ID lookup: GET /resource/{id}/
        3. List+filter: GET /resource/?field=value (including composite-key lookups)
        """
        # Allow mixins to choose lookup endpoints from the input data.
        find_operations = getattr(mixin_class, "get_find_endpoint_operations", None)
        operations = find_operations(ansible_data) if find_operations else mixin_class.get_endpoint_operations()
        get_op = operations.get("get")
        list_op = operations.get("list")

        # --- Singleton resources (e.g. settings, subscriptions) ---
        if getattr(mixin_class, "is_singleton", False):
            if not get_op:
                raise ValueError(f"No GET operation defined for singleton {mixin_class.__name__}")
            url = self._build_url(get_op.path, service=context.service, api_version=context.api_version)
            with self._lock:
                self._http_request_count += 1
            resource = "settings" if self._is_gateway_settings_endpoint(context.service, get_op.path) else mixin_class.__name__
            request_kwargs = {"operation": "find", "resource": resource}
            if get_op.method.upper() == "POST" and get_op.fields:
                api_data = mixin_class.from_ansible_data(ansible_data, context)
                request_kwargs["json"] = {f: getattr(api_data, f) for f in get_op.fields if getattr(api_data, f, None) is not None}
            response = self._make_request(get_op.method, url, **request_kwargs)
            response_body = response.read()
            api_result = json.loads(response_body) if response_body else {}
            # Singleton result transforms may depend on original request inputs,
            # such as client-side filters that are never sent to the API.
            find_transform = getattr(mixin_class, "from_find_result", None)
            ansible_instance = find_transform(api_result, ansible_data, context) if find_transform else mixin_class.from_api(api_result, context)
            from dataclasses import asdict

            return asdict(ansible_instance)

        # Get lookup field from mixin
        lookup_field = mixin_class.get_lookup_field()
        logger.info("DirectHTTPClient: Lookup field for %s: %s", mixin_class.__name__, lookup_field)
        lookup_value = getattr(ansible_data, lookup_field, None)
        logger.info("DirectHTTPClient: Lookup value for %s: %s", mixin_class.__name__, lookup_field)

        # Compute composite-key query params first so they can be used both in
        # ID-based validation and in the list-based fallback path.
        composite_params = {}
        find_api_data = None
        if hasattr(mixin_class, "get_find_list_query_params"):
            try:
                find_api_data = mixin_class.from_ansible_data(ansible_data, context)
                composite_params = mixin_class.get_find_list_query_params(find_api_data) or {}
            except Exception as cp_exc:
                logger.debug("DirectHTTPClient: composite params computation failed: %s", cp_exc)
                raise

        # --- ID-based direct lookup: if the lookup value is a bare integer ---
        # (or a digit string), the caller is referencing the resource by its
        # primary key rather than its name.  Use GET /resource/{id}/ directly
        # instead of a list-filter, which would find nothing.
        if not context.find_by_name and get_op and lookup_value is not None and str(lookup_value).strip().isdigit():
            try:
                id_url = self._build_url(get_op.path.format(id=int(str(lookup_value).strip())), service=context.service, api_version=context.api_version)
                logger.info("DirectHTTPClient: ID-based lookup URL for %s: %s", mixin_class.__name__, id_url)
                with self._lock:
                    self._http_request_count += 1
                id_response = self._make_request(get_op.method, id_url, operation="find", resource=mixin_class.__name__)
                id_body = id_response.read()
                id_data = json.loads(id_body) if id_body else {}
                if id_data.get("id"):
                    # Validate composite-key constraints against the fetched resource.
                    # E.g. a team looked up by integer PK must still belong to the
                    # expected organization.  If a composite field doesn't match,
                    # treat the resource as not found so callers get a no-op.
                    composite_match = True
                    for param_key, param_val in composite_params.items():
                        result_val = id_data.get(param_key)
                        if result_val is None:
                            result_val = id_data.get(f"{param_key}_id")
                        pv = self._normalize_composite_value(param_val)
                        rv = self._normalize_composite_value(result_val)
                        if rv != pv:
                            composite_match = False
                            break
                    if composite_match:
                        ansible_instance = mixin_class.from_api(id_data, context)
                        from dataclasses import asdict

                        logger.info("DirectHTTPClient: ID-based lookup succeeded for %s id=%s", mixin_class.__name__, lookup_value)
                        return asdict(ansible_instance)
                    else:
                        raise ValueError(f"Resource {lookup_value} found but composite key constraints {composite_params} do not match")
            except Exception as id_exc:
                logger.info("DirectHTTPClient: ID-based lookup failed for %s id=%s: %s", mixin_class.__name__, lookup_value, id_exc)
                raise

        if not lookup_value and not composite_params:
            raise ValueError(f"Lookup field '{lookup_field}' not found in data")
        if not list_op:
            raise ValueError(f"List operation not defined for {mixin_class.__name__}")
        query_params = {}
        if lookup_value:
            query_params[lookup_field] = lookup_value
        if composite_params:
            query_params.update(composite_params)
        requires_all_results = getattr(mixin_class, "find_list_requires_all_results", False)
        if callable(requires_all_results):
            requires_all_results = requires_all_results(find_api_data)
        if requires_all_results:
            response_data = self.search_api(
                list_op.path,
                query_params,
                return_all=True,
                max_objects=getattr(mixin_class, "find_list_max_objects", 1000),
                service=context.service,
            )
        else:
            # Build URL with query parameter(s)
            url = self._build_url(list_op.path, query_params, service=context.service, api_version=context.api_version)
            logger.info("DirectHTTPClient: URL for %s: %s", mixin_class.__name__, url)
            # Execute list request
            logger.info("DirectHTTPClient: About to call _make_request for find: method=%s, url=%s", list_op.method, url)
            try:
                # Increment HTTP request counter (thread-safe)
                with self._lock:
                    self._http_request_count += 1
                logger.info("DirectHTTPClient: HTTP request counter incremented for find: %s", self._http_request_count)
                response = self._make_request(list_op.method, url, operation="find", resource=mixin_class.__name__)
                logger.info("DirectHTTPClient: Response for %s: %s", mixin_class.__name__, response)
            except Exception as req_e:
                logger.error("DirectHTTPClient: _make_request for find raised exception: %s", req_e)
                logger.error("DirectHTTPClient: _make_request for find traceback: %s", traceback.format_exc())
                raise
            # Parse response - Ansible's Request response uses .read() to get body
            try:
                response_body = response.read()
                response_data = json.loads(response_body) if response_body else {}
            except Exception as e:
                logger.error("DirectHTTPClient: Failed to parse response: %s", e)
                response_data = {}
        logger.info("DirectHTTPClient: Received list response for %s", mixin_class.__name__)
        response_data = mixin_class.filter_find_results(response_data, find_api_data, lookup_field, lookup_value)
        if context.service == "controller":
            mixin_class.ensure_unique_find_result(response_data, lookup_field, lookup_value)
        api_data = mixin_class.select_find_result(response_data, lookup_field, lookup_value)
        # Some list endpoints omit fields needed for idempotency comparisons.
        # Match PlatformService by fetching the detail representation when
        # the transform declares that the list result is incomplete.
        if getattr(mixin_class, "full_resource_lookup", False) and api_data.get("id") and get_op:
            full_url = self._build_url(get_op.path.replace("{id}", str(api_data["id"])), service=context.service, api_version=context.api_version)
            full_response = self._make_request(get_op.method, full_url, operation="find", resource=mixin_class.__name__)
            full_body = full_response.read()
            if full_body:
                api_data = json.loads(full_body)
        ansible_instance = mixin_class.from_api(api_data, context)
        from dataclasses import asdict

        return asdict(ansible_instance)

    def _execute_operations(
        self, operations: Dict, api_data: Any, context: TransformContext, required_for: str = None, fields_to_null: Optional[set] = None
    ) -> dict:
        """
        Execute endpoint operations (potentially multi-endpoint).

        This handles operations that may require multiple API calls
        (e.g., create user, then associate organizations).
        """
        results = {}
        fields_to_null = fields_to_null or set()
        logger.info("DirectHTTPClient: Executing operations: %s", list(operations))

        # Filter operations by required_for
        relevant_ops = {name: op for name, op in operations.items() if op.required_for == required_for or required_for is None}
        logger.info("DirectHTTPClient: Relevant operations for %s: %s", operations, relevant_ops)
        # Sort by order
        sorted_ops = sorted(relevant_ops.items(), key=lambda x: x[1].order)

        for op_name, endpoint_op in sorted_ops:
            # Check dependencies
            if endpoint_op.depends_on and endpoint_op.depends_on not in results:
                continue
            logger.info("DirectHTTPClient: Checking dependencies for %s: %s", endpoint_op, endpoint_op.depends_on)
            path, request_data = build_endpoint_request(
                endpoint_op,
                api_data,
                context,
                path_values=results,
                fields_to_null=fields_to_null,
                omit_empty_strings=True,
            )
            body_fields = list(request_data) if isinstance(request_data, dict) else "flattened body"
            logger.info("DirectHTTPClient: Built endpoint request path %s with fields %s", path, body_fields)
            url = path
            url = self._build_url(url, service=context.service, api_version=context.api_version)
            logger.info("DirectHTTPClient: URL after building URL: %s", url)

            # Skip secondary (dependent) operations that have no data to send.
            # This prevents calling e.g. /users/{id}/organizations/ when organizations is not set.
            if endpoint_op.depends_on and not request_data:
                logger.info("DirectHTTPClient: Skipping secondary operation %s (no data to send)", op_name)
                continue

            resource = "settings" if self._is_gateway_settings_endpoint(context.service, endpoint_op.path) else None
            if resource is None:
                resource = endpoint_op.path.split("/")[-2] if "/" in endpoint_op.path else "unknown"

            try:
                # Increment HTTP request counter (thread-safe)
                with self._lock:
                    self._http_request_count += 1
                request_options = {"sensitive_payload": True} if endpoint_op.sensitive_payload else {}
                response = self._make_request(
                    endpoint_op.method,
                    url,
                    json=request_data,
                    operation=op_name,
                    resource=resource,
                    **request_options,
                )

                if endpoint_op.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
                    self._invalidate_resource_lookup_cache(context.service, endpoint_op.path)

            except Exception as e:
                if endpoint_op.sensitive_payload:
                    raise APIError.from_sensitive_response(e, op_name) from None
                if self._is_gateway_settings_endpoint(context.service, endpoint_op.path):
                    logger.error("DirectHTTPClient: Gateway settings API call failed: %s", type(e).__name__)
                    response = getattr(e, "response", None)
                    status = getattr(e, "status_code", None) or getattr(response, "status", getattr(response, "code", None))
                    if status is not None:
                        logger.error("DirectHTTPClient: Gateway settings response status: %s", status)
                    raise
                logger.error("DirectHTTPClient: API call failed: %s", e)
                if hasattr(e, "code"):
                    logger.error("Response status: %s", e.code)
                elif hasattr(e, "response") and e.response is not None:
                    status = getattr(e.response, "status", getattr(e.response, "code", "unknown"))
                    logger.error("Response status: %s", status)
                body_formatted = format_error_response_body(e)
                if body_formatted and body_formatted not in str(e):
                    raise ValueError(f"{e}\nResponse body: {body_formatted}") from e
                raise

            # Store result - Ansible's Request response uses .read() to get body
            try:
                response_body = response.read()
                result_data = json.loads(response_body) if response_body else {}
            except Exception as e:
                logger.warning("DirectHTTPClient: Failed to parse response JSON: %s", e)
                result_data = {}
            results[op_name] = result_data

            # Store ID for dependent operations
            if "id" in result_data and "id" not in results:
                results["id"] = result_data["id"]

        # Return main result
        return results.get("create") or results.get("update") or results.get("get") or results

    def direct_request(self, method: str, path: str, data=None, retry_config: Optional[RetryConfig] = None) -> dict:
        """
        Make a raw authenticated HTTP request and return parsed JSON.

        Used by action plugins for non-standard endpoints (e.g. settings/all/).
        POSTs use a single attempt on transient failures.

        Args:
            method: HTTP method ('GET', 'PATCH', 'POST', 'PUT', 'DELETE')
            path: API path (e.g. '/api/gateway/v1/settings/all/')
            data: Optional dict to JSON-encode as request body
            retry_config: Optional retry policy for this request.

        Returns:
            Parsed JSON response dict (empty dict on empty body)
        """
        if not self._authenticated:
            self._authenticate()
            self._authenticated = True

        if self.api_version is None:
            try:
                self.api_version = self._detect_api_version()
            except Exception:
                self.api_version = "1"
            self.session.headers.update({"X-API-Version": str(self.api_version)})

        url = self._build_url(path)
        kwargs = {}
        if data is not None:
            kwargs["data"] = json.dumps(data).encode("utf-8")
        if retry_config is not None:
            kwargs["retry_config"] = retry_config

        request_path = urlparse(url).path
        request_service = request_path.split("/", maxsplit=3)[2] if request_path.startswith("/api/") else "gateway"
        resource = "settings" if self._is_gateway_settings_endpoint(request_service, request_path) else path
        response = self._make_request(method.upper(), url, operation="direct_request", resource=resource, **kwargs)
        try:
            response_body = response.read()
            return json.loads(response_body) if response_body else {}
        except Exception:
            return {}
