#!/usr/bin/env python
# -*- coding: utf-8 -*-

# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Base action plugin for platform resources.

Provides common functionality inherited by all resource action plugins.
"""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from collections import ChainMap
from dataclasses import asdict, fields
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, NamedTuple, Optional, Tuple, Union
from urllib.parse import urlsplit

import yaml
from ansible.errors import AnsibleError
from ansible.module_utils.common.arg_spec import ArgumentSpecValidator
from ansible.module_utils.common.validation import check_type_dict, check_type_list
from ansible.plugins.action import ActionBase
from ansible.utils.display import Display
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import ProcessManager
from ansible_collections.ansible.platform.plugins.plugin_utils.manager.rpc_client import ManagerRPCClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.direct_client import DirectHTTPClient
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import ResourceNotFoundError, get_error_response_body
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.idempotency import canonical_json_object
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.registry import APIVersionRegistry
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import should_omit_empty_update_string


@lru_cache(maxsize=1)
def _api_version_registry() -> APIVersionRegistry:
    """Return the action-side registry used to identify a resource's API service."""
    return APIVersionRegistry()


# ---------------------------------------------------------------------------
# Logging strategy for action plugins
# ---------------------------------------------------------------------------
# Action plugins always use self._display (Ansible-native) instead of Python's
# logging module.  self._display writes to BOTH the terminal (at the right
# verbosity level) AND ANSIBLE_LOG_PATH unconditionally — so every vv/vvv/vvvv
# call always lands in the log file regardless of how ansible-playbook was run.
#
# Verbosity mapping used throughout this file:
#   self._display.vvvv(msg)    DEBUG   — visible at -vvvv, always in log file
#   self._display.vvv(msg)     INFO    — visible at -vvv,  always in log file
#   self._display.vv(msg)      INFO    — visible at -vv,   always in log file
#   self._display.warning(msg) WARNING — always visible, always in log file
#   self._display.error(msg)   ERROR   — always visible, always in log file
#
# plugin_utils/ modules (which have no self._display) keep using Python's
# logging.getLogger(__name__) — those run in the connection subprocess where
# Ansible correctly wires up the file handler.
# ---------------------------------------------------------------------------
display = Display()

_GATEWAY_HOST_VAR_NAMES = ("aap_hostname", "gateway_hostname", "gateway_url")
_GATEWAY_CONNECTION_VAR_NAMES = frozenset(
    {
        *_GATEWAY_HOST_VAR_NAMES,
        "aap_username",
        "gateway_username",
        "aap_password",
        "gateway_password",
        "aap_token",
        "gateway_token",
        "aap_validate_certs",
        "gateway_validate_certs",
        "validate_certs",
        "aap_ca_bundle",
        "gateway_ca_bundle",
        "ansible_platform_ca_bundle",
        "aap_request_timeout",
        "gateway_request_timeout",
        "request_timeout",
        "aap_max_retries",
        "max_retries",
        "aap_retry_backoff_factor",
        "retry_backoff_factor",
        "persistent_manager_idle_timeout",
        "platform_connection_mode",
    }
)


def _gateway_url_identity(url: str) -> tuple[str, Optional[str], Optional[int], str, str, str]:
    """Normalize the Gateway endpoint for comparison with a connection URL."""
    parsed = urlsplit(url)
    port = parsed.port
    if port is None:
        port = {"http": 80, "https": 443}.get(parsed.scheme)
    return parsed.scheme, parsed.hostname, port, parsed.path.rstrip("/"), parsed.query, parsed.fragment


class ValidatedActionInput(NamedTuple):
    """Argument specification, validated parameters, and validation warnings."""

    argspec: dict
    validated_params: dict
    warnings: list[str]


def _manager_process_entry(
    socket_path,
    socket_dir,
    inventory_hostname,
    gateway_url,
    gateway_username,
    gateway_password,
    gateway_token,
    gateway_validate_certs,
    gateway_request_timeout,
    authkey_b64,
    sys_path,
):
    """
    Entry point for the manager process.

    This is a module-level function so it can be pickled for multiprocessing.spawn.
    Uses the same pattern as python-multiproc repository.
    """
    # Redirect stderr to a file for debugging
    error_log_path = Path(socket_dir) / f"manager_error_{inventory_hostname}.log"
    stderr_log = Path(socket_dir) / f"manager_stderr_{inventory_hostname}.log"

    try:
        sys.stderr = open(stderr_log, "w", buffering=1)
        sys.stdout = open(stderr_log, "a", buffering=1)
    except Exception:
        pass  # Continue without redirecting

    try:
        # Restore parent's sys.path in child process (spawn starts fresh)
        sys.path = sys_path

        # Decode authkey from base64 string
        authkey = base64.b64decode(authkey_b64.encode("utf-8"))

        # Write to log immediately to capture any early failures
        with open(error_log_path, "w") as f:
            f.write(f"Process started, socket_path={socket_path}\n")
            f.write(f"sys.path has {len(sys_path)} entries\n")
            f.write(f"Manager starting at {socket_path}\n")
            f.write(f"About to create service with base_url={gateway_url}\n")
            f.flush()
    except Exception as e:
        # Can't even write to log, print to stderr
        print(f"ERROR in early startup: {e}", file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        sys.exit(1)

    try:
        from ansible_collections.ansible.platform.plugins.plugin_utils.manager.platform_manager import PlatformManager, PlatformService
        from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import GatewayConfig

        with open(error_log_path, "a") as f:
            f.write("Imports successful\n")
            f.flush()

        # Create GatewayConfig
        try:
            config = GatewayConfig(
                base_url=gateway_url,
                username=gateway_username,
                password=gateway_password,
                oauth_token=gateway_token,
                verify_ssl=gateway_validate_certs,
                request_timeout=gateway_request_timeout,
                connection_mode="experimental",  # Persistent manager is always experimental mode
            )
            with open(error_log_path, "a") as f:
                f.write("GatewayConfig created successfully\n")
                f.flush()
        except Exception as config_err:
            with open(error_log_path, "a") as f:
                f.write(f"GatewayConfig creation failed: {config_err}\n")
                f.write(traceback.format_exc())
                f.flush()
            raise

        # Create service
        try:
            service = PlatformService(config)
            with open(error_log_path, "a") as f:
                f.write("Service created successfully\n")
                f.flush()
        except Exception as service_err:
            with open(error_log_path, "a") as f:
                f.write(f"Service creation failed: {service_err}\n")
                f.write(traceback.format_exc())
                f.flush()
            raise

        with open(error_log_path, "a") as f:
            f.write("Service created\n")
            f.flush()

        # Register with manager (must happen before creating manager instance)
        # Store service in a closure to avoid pickling issues
        _service_ref = [service]

        def _get_service():
            return _service_ref[0]

        PlatformManager.register("get_platform_service", callable=_get_service)

        with open(error_log_path, "a") as f:
            f.write("Service registered\n")
            f.flush()

        # Create manager instance (like python-multiproc pattern)
        manager = PlatformManager(address=socket_path, authkey=authkey)

        with open(error_log_path, "a") as f:
            f.write("Manager instance created\n")
            f.flush()

        # Start manager server
        # Note: We use get_server().serve_forever() instead of manager.start()
        # because manager.start() internally uses multiprocessing which causes issues
        # when we're already in a subprocess
        server = manager.get_server()

        with open(error_log_path, "a") as f:
            f.write("Server obtained, starting serve_forever()\n")
            f.flush()

        server.serve_forever()

    except Exception as e:
        # Log to a temp file for debugging
        with open(error_log_path, "a") as f:
            f.write(f"\n\nManager startup failed: {e}\n")
            f.write(traceback.format_exc())
        sys.exit(1)


class BaseResourceActionPlugin(ActionBase):
    """
    Base action plugin for all platform resources.

    Provides common functionality:
    - Manager spawning/connection (_get_or_spawn_manager)
    - Input/output validation (_validate_data)
    - ArgumentSpec generation (_build_argspec_from_docs)

    Subclasses must define:
    - MODULE_NAME: Name of the resource (e.g., 'user', 'organization')
    - DOCUMENTATION: Module documentation string
    - ANSIBLE_DATACLASS: The Ansible dataclass type

    Example subclass:
        class ActionModule(BaseResourceActionPlugin):
            MODULE_NAME = 'user'

            def run(self, tmp=None, task_vars=None):
                # Use inherited methods
                manager = self._get_or_spawn_manager(task_vars)
                # ... implement resource-specific logic
    """

    MODULE_NAME = None  # Subclass must override

    # Action plugins in ansible.platform always target localhost (Gateway is
    # an HTTP API, connection is always local).  Ansible's fork-based async
    # mechanism writes job-status files on the managed node; because the
    # managed node IS the controller here, async_status can poll those files
    # correctly.  Setting this to True restores the async: / poll: 0 behaviour
    # that infra.aap_configuration gateway roles depend on.
    _supports_async = True
    # -----------------------------------------------------------------
    # Declarative class variables: set these in a subclass to get a
    # fully-working action plugin without overriding run().
    #
    #   MODEL_CLASS   – the AnsibleXxx dataclass for this resource
    #   LOOKUP_FIELD  – field used for existence checks (default 'name')
    #
    # Example:
    #   class ActionModule(BaseResourceActionPlugin):
    #       MODULE_NAME  = 'service'
    #       MODEL_CLASS  = AnsibleService
    #       LOOKUP_FIELD = 'name'   # optional; 'name' is the default
    # -----------------------------------------------------------------
    MODEL_CLASS = None  # type: Optional[type]
    LOOKUP_FIELD = "name"

    # Modules whose earlier implementations returned flat resource results.
    _FLAT_RESULT_COMPAT_MODULES = {
        "gateway": frozenset(
            {
                "application",
                "authenticator",
                "authenticator_map",
                "authenticator_user",
                "ca_certificate",
                "http_port",
                "organization",
                "role_definition",
                "role_team_assignment",
                "role_user_assignment",
                "route",
                "service",
                "service_cluster",
                "service_key",
                "service_node",
                "service_type",
                "team",
                "ui_plugin_route",
                "user",
            }
        ),
        "controller": frozenset(
            {
                "controller_credential",
                "controller_credential_input_source",
                "controller_credential_type",
                "controller_project",
                "execution_environment",
                "group",
                "host",
                "instance_group",
                "instance",
                "inventory",
                "inventory_source",
                "job_template",
                "label",
                "notification_template",
                "schedule",
                "workflow_job_template",
                "workflow_job_template_node",
            }
        ),
        "eda": frozenset(
            {
                "decision_environment",
                "eda_credential",
                "eda_credential_input_source",
                "eda_credential_type",
                "event_stream",
            }
        ),
    }

    # Gateway write aliases follow the shipped stable-2.7 contract. The audit in
    # docs/compatibility/flat-result-contract-audit.md pins the release.
    # Role assignments used custom result builders.
    _FLAT_RESULT_GATEWAY_WRITE_MODULES = (_FLAT_RESULT_COMPAT_MODULES["gateway"] - {"role_team_assignment", "role_user_assignment"}) | {"feature_flag"}

    # Custom Gateway assignment helpers used create_if_needed() rather than
    # update_if_needed(); their check-mode update path did not add a flat ID.
    _FLAT_RESULT_CHECK_MODE_UPDATE_MODULES = {
        "gateway": _FLAT_RESULT_COMPAT_MODULES["gateway"] - {"authenticator_user", "role_team_assignment", "role_user_assignment"},
        "controller": _FLAT_RESULT_COMPAT_MODULES["controller"],
    }

    # Only these earlier module implementations returned a flat resource ID
    # from state: exists. Shared action-plugin support does not imply that the
    # earlier result contract included a top-level ID.
    _FLAT_RESULT_EXISTS_MODULES = {
        "gateway": frozenset(
            {
                "application",
                "authenticator",
                "authenticator_map",
                "authenticator_user",
                "ca_certificate",
                "http_port",
                "organization",
                "role_definition",
                "route",
                "service",
                "service_cluster",
                "service_key",
                "service_node",
                "service_type",
                "team",
                "ui_plugin_route",
                "user",
            }
        ),
        "controller": frozenset(
            {
                "controller_credential",
                "controller_credential_input_source",
                "controller_credential_type",
                "controller_project",
                "execution_environment",
                "group",
                "host",
                "instance_group",
                "inventory",
                "inventory_source",
                "job_template",
                "label",
                "notification_template",
                "schedule",
                "workflow_job_template",
                "workflow_job_template_node",
            }
        ),
        "eda": frozenset({"eda_credential_input_source"}),
    }

    # Shared constants used by the standard run() and concrete subclasses
    # Fields that are sent TO the API as operation directives but never returned
    # by GET/LIST responses.  Including them in idempotency comparisons always
    # produces false positives because find_result will have None for them while
    # the task may supply a concrete value (e.g. mark_previous_inactive=False).
    # Subclasses should override this with module-specific write-only fields.
    _WRITE_ONLY_FIELDS: frozenset = frozenset()

    # For these fields, keep the declared defaults for create and enforced.
    # A present update uses only values supplied by the caller.
    _DEFAULT_FIELDS_TO_OMIT_ON_UPDATE: frozenset[str] = frozenset()

    # Fields whose API transforms already clear an omitted value to an empty string.
    _ENFORCED_EMPTY_STRING_FIELDS: frozenset[str] = frozenset()

    # Explicit empty strings that the resource API accepts as clears during updates.
    # None preserves legacy comparison behavior; an explicit set omits other empty strings.
    _CLEARABLE_STRING_FIELDS: Optional[frozenset[str]] = None

    # Fields whose API update hook clears an omitted value to null.
    _ENFORCED_NULL_FIELDS: frozenset[str] = frozenset()

    # Some resources expose updates and lookups but have immutable lifecycles.
    _UNSUPPORTED_OPERATIONS: frozenset[str] = frozenset()

    # API-generated fields returned flat only (not in nested dict, not round-trip safe as input).
    # Subclasses override with module-specific fields.
    _EXTRA_RETURN_FIELDS: frozenset = frozenset()

    # Fields omitted from both nested and flat results.
    _EXCLUDED_RESULT_FIELDS: frozenset[str] = frozenset()

    # Selector IDs that are user-visible response fields. Other ``*_id`` fields
    # are stripped from final output because they are internal resolved FKs.
    _PRESERVE_RESULT_ID_FIELDS: frozenset = frozenset()

    # Fields the API stores as space-separated strings but argument_spec declares as list.
    # Conversion is applied in the output layer only so the internal update path is unaffected.
    # Subclasses override with module-specific fields.
    _SPACE_SEPARATED_LIST_FIELDS: frozenset = frozenset()

    # Argspec constraints not expressible in DOCUMENTATION (validate-modules rejects them).
    _NO_LOG_FIELDS: frozenset = frozenset()
    _MUTUALLY_EXCLUSIVE: list = []
    _REQUIRED_TOGETHER: list = []
    _REQUIRED_ONE_OF: list = []
    _REQUIRED_IF: list = []

    # Public reference names mapped to the existing runtime field. Keep the
    # runtime alias order, conflict precedence, and result keys for migrated inputs.
    _LEGACY_REFERENCE_FIELDS: dict[str, str] = {}

    # Deprecated argspec fields: {field_name: (warning_message, version_removed)}.
    # Populated from validated_params, warned, and stripped before MODEL_CLASS is built.
    _DEPRECATED_FIELDS: dict = {}

    # FK fields whose values CAN change via an update operation.  For these
    # fields the case-3 skip in _should_update() (non-digit name string vs
    # digit string from from_api()) is suppressed so that a name change like
    # service_cluster='eda' vs current '3' actually triggers the update path.
    # Without this, the skip would mask genuine FK changes.
    # Subclasses override this to list mutable FK fields for their resource.
    _MUTABLE_FK_FIELDS: frozenset = frozenset()

    # Nullable relationships accepting an empty string to clear the reference.
    # APIs return null after clearing; these values compare as equivalent.
    _NULLABLE_FK_FIELDS: frozenset = frozenset()

    # Fields where list order does not matter for idempotency comparison.
    # By default, list comparison is order-sensitive (safer).  Subclasses
    # opt in specific fields where the API may return items in a different
    # order than the user specified (e.g. permissions lists).
    # Example:  _ORDER_INSENSITIVE_FIELDS = frozenset({"permissions"})
    _ORDER_INSENSITIVE_FIELDS: frozenset = frozenset()

    # Fields represented as dictionaries in task arguments and JSON object
    # strings by some API responses. Subclasses opt in only fields whose API
    # contract treats both representations as the same object.
    _JSON_OBJECT_FIELDS: frozenset = frozenset()

    # Result fields whose API types intentionally differ from their input
    # argument types. These retain the manager's API-normalized values.
    _PRESERVE_OUTPUT_FIELDS: frozenset = frozenset()

    _AUTH_PARAMS = frozenset(
        {
            "gateway_hostname",
            "gateway_username",
            "gateway_password",
            "gateway_token",
            "gateway_validate_certs",
            "gateway_request_timeout",
            "aap_hostname",
            "aap_username",
            "aap_password",
            "aap_token",
            "aap_validate_certs",
            "aap_request_timeout",
            "aap_max_retries",
            "aap_retry_backoff_factor",
            "max_retries",
            "retry_backoff_factor",
            "aap_ca_bundle",
            "gateway_ca_bundle",
            "ansible_platform_ca_bundle",
            "persistent_manager_idle_timeout",
        }
    )
    _ANSIBLE_DIRECTIVES = frozenset({"state", "new_name"})
    _READ_ONLY_FIELDS = frozenset({"id", "created", "modified", "url"})

    # Class-level tracking of spawned manager processes
    # Key: socket_path, Value: (process, socket_path, authkey_b64)
    _spawned_processes = {}  # type: dict

    # Playbook task tracking: track total tasks and completed tasks per play
    # NOTE: Using file-based tracking for process-safety (works across forks)
    # Class-level dict would not work with Ansible's fork/worker processes

    # Track which manager each task uses
    # Key: task_uuid, Value: socket_path
    _task_to_manager = {}  # type: dict

    # ------------------------------------------------------------------
    # Subclass extension hooks
    # Override these in a subclass to customise run() behaviour without
    # duplicating the full pipeline.
    # ------------------------------------------------------------------

    def _resolve_lookup(self, resource: Any, resource_data: dict, validated_params: dict) -> None:
        """Called after MODEL_CLASS is instantiated.

        Override to mutate *resource* and *resource_data* in place —
        for example, to treat a numeric lookup-field value as an ID.
        Default: no-op.

        Args:
            resource: The MODEL_CLASS instance just built.
            resource_data: The filtered dict used to build *resource*.
            validated_params: Full validated input parameters.
        """

    @staticmethod
    def _set_job_timing(result: dict, job_data: dict) -> None:
        """Populate Controller timing fields with Ansible's boolean finished flag.

        Args:
            result: Action result to update in place.
            job_data: Controller job response containing timing fields.
        """
        for field in ("elapsed", "started"):
            result[field] = job_data.get(field)
        result["finished"] = bool(job_data.get("finished"))
        result["finished_at"] = job_data.get("finished")

    @staticmethod
    def _is_resource_not_found(exc: Exception) -> bool:
        """Return whether a find error represents an ordinary missing resource.

        Generic HTTP 404s are ambiguous: route failures may have no body or
        return JSON too. Only the API's explicit model-miss detail is treated
        as absence; other HTTP failures must surface to the caller.

        Args:
            exc: Error raised while looking up a resource.

        Returns:
            bool: True when the error uses a recognized not-found response.
        """
        if isinstance(exc, ResourceNotFoundError):
            return True
        status_code = getattr(exc, "status_code", None)
        if status_code is None:
            details = getattr(exc, "details", None)
            if isinstance(details, dict):
                status_code = details.get("status_code")
        if status_code is None:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
        if status_code is None:
            status_code = getattr(exc, "code", None)
        if status_code is not None:
            if str(status_code) != "404":
                return False
            return BaseResourceActionPlugin._is_explicit_resource_not_found_response(get_error_response_body(exc))

        if not isinstance(exc, ValueError):
            return False
        message = str(exc).lower()
        return (
            message == "not found"
            or (message.startswith("resource with ") and message.endswith("not found"))
            or message.startswith("resource not found")
            or (message.startswith("resource '") and message.endswith(" not found"))
        )

    @staticmethod
    def _is_explicit_resource_not_found_response(body: str) -> bool:
        """Recognize the Gateway's model-specific JSON not-found response."""
        if not body:
            return False
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, TypeError):
            return False
        if not isinstance(payload, dict) or "error" in payload:
            return False
        detail = payload.get("detail")
        if not isinstance(detail, str):
            return False
        normalized_detail = detail.strip().casefold()
        return normalized_detail.startswith("no ") and normalized_detail.endswith(" matches the given query.")

    @staticmethod
    def _is_resource_scope_mismatch(exc: Exception) -> bool:
        """Return whether an ID lookup found a resource outside the requested scope."""
        message = str(exc).lower()
        return "composite key" in message and ("does not match" in message or "do not match" in message)

    def _find_existing_resource(self, manager: Any, resource_data: dict) -> dict:
        """Find a resource using its declared lookup fields.

        Resource actions may override this to support lookup aliases such as a
        rename target while retaining the common CRUD state machine.

        Args:
            manager: Client used to query the API.
            resource_data: Validated resource fields used for the lookup.

        Returns:
            dict: The matching resource.
        """
        return manager.execute(operation="find", module_name=self.MODULE_NAME, ansible_data=resource_data)

    def _rename_lookup_data(self, resource_data: dict, new_name: str) -> dict:
        """Use the literal rename target as the lookup value within the current scope.

        Args:
            resource_data: Validated resource fields and lookup scope.
            new_name: Requested name of the rename target.

        Returns:
            dict: Data for finding the target by name.
        """
        lookup_data = {**resource_data, self.LOOKUP_FIELD: new_name, "_platform_find_by_name": True}
        lookup_data.pop("new_name", None)
        lookup_data.pop("id", None)
        return lookup_data

    def _build_ansible_data(self, resource: Any, validated_params: dict, operation: str) -> dict:
        """Build the ansible_data dict that is sent to manager.execute().

        The default uses ``asdict(resource)`` which includes every dataclass
        field.  Override when only the explicitly-provided task fields should
        be forwarded (e.g. to avoid sending dataclass defaults that overwrite
        server-side values).

        Args:
            resource: The MODEL_CLASS instance.
            validated_params: Full validated input parameters.
            operation: The resolved operation string (create/update/delete/find).

        Returns:
            dict: Data to pass as ``ansible_data`` to manager.execute().
        """
        explicit_fields = getattr(self, "_explicit_fields_to_send", None)
        if explicit_fields is not None:
            data = {field: getattr(resource, field) for field in explicit_fields if hasattr(resource, field)}
            if getattr(resource, "id", None) is not None:
                data["id"] = resource.id
            return data

        return asdict(resource)

    def _pre_execute_hook(self, ansible_data: dict, write_only_data: dict, validated_params: dict, operation: str) -> None:
        """Called immediately before the final manager.execute() call.

        Override to mutate *ansible_data* in place — for example, to
        conditionally strip write-only fields based on other parameters.
        Default: no-op.

        Args:
            ansible_data: The dict about to be sent to manager.execute().
            write_only_data: Fields that were popped from resource_data
                because they are in _WRITE_ONLY_FIELDS (not part of MODEL_CLASS).
            validated_params: Full validated input parameters.
            operation: The resolved operation string.
        """

    def _build_resource(self, resource_data: dict) -> Any:
        """Construct the resource model from filtered task parameters.

        Launch-style action plugins can override this when their argument
        specification contains control parameters that are not model fields.
        The default preserves the existing CRUD action-plugin behavior.
        """
        return self.MODEL_CLASS(**resource_data)

    @staticmethod
    def _extract_launch_metadata(job_data: dict) -> dict:
        """Extract audit metadata from a Controller job API response.

        Args:
            job_data: Controller job detail dict (must contain summary_fields).

        Returns:
            dict: Keys ``user_name`` and/or ``job_template_name`` when present.
        """
        if not isinstance(job_data, dict):
            return {}
        metadata: dict = {}
        summary = job_data.get("summary_fields") or {}
        created_by = summary.get("created_by") or {}
        if isinstance(created_by, dict) and created_by.get("username"):
            metadata["user_name"] = created_by["username"]
        for key in ("job_template", "workflow_job_template"):
            ref = summary.get(key) or {}
            if isinstance(ref, dict) and ref.get("name"):
                metadata["job_template_name"] = ref["name"]
                break
        return metadata

    @staticmethod
    def _current_job_metadata(task_vars: Optional[dict]) -> dict:
        """Return current Controller job metadata exposed to the running playbook."""
        if not isinstance(task_vars, dict):
            return {}

        metadata = {}
        for field in ("job_id", "job_template_name", "user_name"):
            for prefix in ("tower_", "awx_"):
                value = task_vars.get(f"{prefix}{field}")
                if value is not None:
                    metadata[field] = value
                    break
        return metadata

    @classmethod
    def _inject_current_job_metadata(cls, extra_vars: Optional[dict], task_vars: Optional[dict]) -> Optional[dict]:
        """Add current-job metadata under a dedicated key when launch variables exist."""
        metadata = cls._current_job_metadata(task_vars)
        if not metadata or not extra_vars:
            return extra_vars

        merged = dict(extra_vars)
        existing = merged.get("controller_job_metadata")
        if isinstance(existing, dict):
            merged["controller_job_metadata"] = {**metadata, **existing}
        elif "controller_job_metadata" not in merged:
            merged["controller_job_metadata"] = metadata
        return merged

    def _prepare_action(self, tmp: object = None, task_vars: Optional[dict] = None) -> dict:
        """Prepare the common inputs needed by an action plugin.

        This helper deliberately stops before operation detection and manager
        execution.  It is therefore usable by non-CRUD action plugins without
        entering the idempotency state machine implemented by :meth:`run`.

        Args:
            tmp: Temporary directory passed through to Ansible's base action.
            task_vars: Ansible task variables used to initialize the manager.

        Returns:
            dict: A dictionary containing ``result``, ``argspec``,
                ``validated_params``, ``resource_data``, ``write_only_data``,
                and ``manager``.
        """
        if task_vars is None:
            task_vars = {}
        self._task_vars = task_vars
        result = super(BaseResourceActionPlugin, self).run(tmp, task_vars)
        del tmp

        validated_input = self._validate_action_input()
        argspec = validated_input.argspec
        validated_params = validated_input.validated_params
        warnings = getattr(validated_input, "warnings", [])
        if warnings:
            result.setdefault("warnings", []).extend(warnings)
        manager, facts_to_set = self._get_or_spawn_manager(task_vars)
        self._client = manager
        if facts_to_set:
            result["ansible_facts"] = facts_to_set
            result["_ansible_facts_cacheable"] = True

        explicit_fields = getattr(self, "_explicit_fields_to_send", None)
        preserve_explicit_nulls = getattr(self, "_preserve_explicit_nulls_for_update", False)
        resource_data = {
            k: v
            for k, v in validated_params.items()
            if k not in self._AUTH_PARAMS and (v is not None or (preserve_explicit_nulls and explicit_fields is not None and k in explicit_fields))
        }

        for field, (msg, version) in self._DEPRECATED_FIELDS.items():
            if resource_data.pop(field, None) is not None:
                result.setdefault("deprecations", []).append({"msg": msg, "version": version, "collection_name": "ansible.platform"})

        write_only_data = {f: resource_data.pop(f) for f in self._WRITE_ONLY_FIELDS if f in resource_data}

        return {
            "result": result,
            "argspec": argspec,
            "validated_params": validated_params,
            "resource_data": resource_data,
            "write_only_data": write_only_data,
            "manager": manager,
        }

    def _validate_action_input(self) -> ValidatedActionInput:
        """Validate the original task arguments against the module documentation.

        This input-only helper lets custom action plugins validate before they
        extract control fields or perform a preparatory API request. The shared
        preparation path uses the same helper before it creates the manager.

        Returns:
            ValidatedActionInput: The generated argument specification, validated
                parameters, and alias conflict warnings.
        """
        doc = self._get_documentation()
        argspec = self._build_argspec_from_docs(doc) if doc else None
        if not argspec:
            raise AnsibleError("Could not load DOCUMENTATION for %s module" % self.MODULE_NAME)

        # Ansible's required and conditional constraints check whether a key is
        # present, even when its value is None. Normal resource payloads omit
        # None, so treat it as absent during validation; composite imports opt
        # into restoring explicitly supplied nulls after validation below.
        documented_fields = argspec.get("argument_spec", {})
        validation_args = {
            key: value for key, value in self._task.args.items() if value is not None and (key not in self._READ_ONLY_FIELDS or key in documented_fields)
        }
        validated_input = self._validate_data(validation_args, argspec, "input")
        validated_params = dict(validated_input.validated_parameters)
        # Ansible retains supplied aliases alongside their canonical names.
        # Resource models accept only the canonical fields.
        for spec in argspec.get("argument_spec", {}).values():
            for alias in spec.get("aliases", []):
                validated_params.pop(alias, None)
        warnings = ["Both option %s and its alias %s are set." % (warning["option"], warning["alias"]) for warning in getattr(validated_input, "_warnings", [])]
        explicit_fields = getattr(self, "_explicit_fields_to_send", None)
        if getattr(self, "_preserve_explicit_nulls_for_update", False) and explicit_fields is not None:
            validated_params.update({key: None for key in explicit_fields if key in self._task.args and self._task.args[key] is None})
        return ValidatedActionInput(argspec=argspec, validated_params=validated_params, warnings=warnings)

    def _explicit_list_items(self, field: str, validated_items: list[dict]) -> list[dict]:
        """Use validated values for the keys the caller supplied in each list item."""
        supplied_items = check_type_list(self._task.args.get(field, validated_items))
        explicit_items = []
        for supplied_item, validated_item in zip(supplied_items, validated_items, strict=True):
            supplied_fields = check_type_dict(supplied_item)
            explicit_items.append({key: validated_item[key] for key in supplied_fields})
        return explicit_items

    def _delegated_gateway_vars(self, task_vars: dict) -> Optional[dict]:
        """Return the delegated host's variable mapping when delegation is active."""
        delegate_to = getattr(self._task, "delegate_to", None)
        if not isinstance(delegate_to, str) or not delegate_to:
            return None

        delegated_vars_by_host = task_vars.get("ansible_delegated_vars")
        if not isinstance(delegated_vars_by_host, dict):
            return None

        delegated_vars = delegated_vars_by_host.get(delegate_to)
        return delegated_vars if isinstance(delegated_vars, dict) else None

    def _effective_gateway_task_vars(self, task_vars: dict) -> dict:
        """Use delegated-host variables without inheriting the original host's Gateway settings."""
        delegated_vars = self._delegated_gateway_vars(task_vars)
        if delegated_vars is None:
            return task_vars

        # Remove all Gateway aliases first so an original-host alias cannot outrank
        # a different alias supplied by the delegated host (or leak credentials).
        effective = {key: value for key, value in task_vars.items() if key not in _GATEWAY_CONNECTION_VAR_NAMES}
        effective.update(delegated_vars)
        effective["inventory_hostname"] = getattr(self._task, "delegate_to")
        return effective

    def _template_gateway_task_vars(self, task_vars: dict, *, template_vars: Optional[dict] = None) -> dict:
        """Template Gateway settings, optionally against delegated-host variables."""
        effective = dict(task_vars)
        original_available_variables = None
        try:
            if template_vars is not None:
                original_available_variables = self._templar.available_variables
                self._templar.available_variables = template_vars

            for key in _GATEWAY_CONNECTION_VAR_NAMES.intersection(effective):
                try:
                    effective[key] = self._templar.template(effective[key])
                except Exception:
                    if not self._task.no_log:
                        self._display.warning(f"Could not template connection variable {key}")
        finally:
            if template_vars is not None:
                self._templar.available_variables = original_available_variables
        return effective

    def _get_or_spawn_manager(self, task_vars: dict) -> Tuple[Union["DirectHTTPClient", "ManagerRPCClient"], Optional[Dict[str, Any]]]:
        """
        Dispatcher: Get connection client from the connection plugin.

        This method delegates to the connection plugin (e.g., 'ansible.platform.http')
        which handles routing between persistent and direct (ephemeral) modes.

        Connection modes (determined by connection plugin):
        - Persistent mode: Returns ManagerRPCClient (long-lived manager process)
        - Direct mode: Returns ManagerRPCClient (ephemeral manager, shut down after task)

        Args:
            task_vars: Task variables from Ansible

        Returns:
            Tuple[Union[DirectHTTPClient, ManagerRPCClient], Optional[Dict[str, Any]]]:
            (client, facts_dict) where client is ManagerRPCClient (persistent or
            ephemeral) and facts_dict contains facts to set for persistent mode
            (None for direct mode).

        Raises:
            AnsibleError: If gateway URL is missing or connection plugin doesn't support get_client()
            RuntimeError: If manager fails to start
        """
        # Composite actions such as ``import`` may delegate resource work to a
        # resource action plugin while sharing their already-open manager.
        manager_override = getattr(self, "_manager_override", None)
        if manager_override is not None:
            return manager_override, None

        # Import platform SDK modules
        from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import extract_gateway_config

        # Ansible keeps the original host in task_vars for delegated tasks.
        # Connection settings and their templates must come from the delegated host.
        delegated_gateway_vars = self._delegated_gateway_vars(task_vars)
        effective_task_vars = self._effective_gateway_task_vars(task_vars)

        # Collect task-level environment vars (e.g. SSL_CERT_FILE, REQUESTS_CA_BUNDLE, proxy
        # settings) and inventory aap_ca_bundle BEFORE dispatching so they reach the manager
        # subprocess regardless of which connection mode is in use (local, http-direct, http-persistent).
        task_env: dict = {}
        for _env_block in self._task.environment or []:
            if isinstance(_env_block, dict):
                try:
                    _resolved = self._templar.template(_env_block)
                    if isinstance(_resolved, dict):
                        task_env.update(_resolved)
                except Exception as _env_err:
                    self._display.vvvv(f"Could not resolve task environment block: {_env_err}")
        if task_env:
            self._display.vvvv(f"Forwarding {len(task_env)} task-level env var(s) to manager: {list(task_env.keys())}")

        templated_task_vars = self._template_gateway_task_vars(effective_task_vars, template_vars=delegated_gateway_vars)
        connection_vars = task_vars if delegated_gateway_vars is None else delegated_gateway_vars
        ansible_host = self._play_context.remote_addr or connection_vars.get("ansible_host")
        generic_http_url = (
            self._connection.transport == "ansible.platform.http"
            and isinstance(ansible_host, str)
            and not any(self._task.args.get(key) or templated_task_vars.get(key) for key in _GATEWAY_HOST_VAR_NAMES)
            and urlsplit(ansible_host).scheme in {"http", "https"}
        )
        gateway_config = extract_gateway_config(
            task_args=self._task.args,
            host_vars=templated_task_vars,
            required=not generic_http_url,
            environment=ChainMap(task_env, os.environ),
        )
        if generic_http_url and _gateway_url_identity(ansible_host) != _gateway_url_identity(gateway_config.base_url):
            raise AnsibleError("Set aap_hostname to select the Gateway for ansible.platform.http. An ansible_host URL does not set the Gateway.")

        # DISPATCHER: Delegate to connection plugin's get_client() when available;
        # otherwise support connection: local by spawning an ephemeral manager.
        try:
            if hasattr(self._connection, "get_client"):
                self._display.vvvv(f"Dispatching to connection plugin get_client() (type={type(self._connection).__name__})")

                client, facts_to_set = self._connection.get_client(effective_task_vars, gateway_config, task_env=task_env or None)
                self._display.vvvv(f"Got client from connection plugin: {type(client).__name__}")
                return client, facts_to_set
            else:
                # Fallback: connection is local (or other) — spawn ephemeral manager so tasks still work
                self._display.vv(
                    f"Connection '{self._connection.transport}' has no get_client(); using ephemeral manager. "
                    "Set 'connection: ansible.platform.http' for persistent mode."
                )
                from ansible_collections.ansible.platform.plugins.plugin_utils.manager.process_manager import spawn_ephemeral_client

                client, facts_to_set = spawn_ephemeral_client(effective_task_vars, gateway_config, task_env=task_env or None)
                return client, facts_to_set
        except Exception as e:
            tb = traceback.format_exc()
            self._display.error(f"Failed in _get_or_spawn_manager dispatcher: {type(e).__name__}: {e}")
            self._display.error(f"Traceback: {tb}")

            # Write full traceback to file for debugging
            try:
                with open("/tmp/ansible_platform_error.log", "w") as f:
                    f.write(f"Error: {type(e).__name__}: {e}\n\n")
                    f.write(f"Full Traceback:\n{tb}\n")
            except OSError:
                pass

            raise

    # NOTE: _get_direct_client() method removed - now handled by connection plugin's get_client()

    def _get_or_spawn_persistent_manager(self, task_vars: dict, gateway_config: Any) -> Tuple["ManagerRPCClient", Optional[Dict[str, Any]]]:
        """
        Get existing persistent manager or spawn new one (experimental mode).

        This is the original persistent manager logic, now only used when
        connection_mode is 'experimental'.

        Args:
            task_vars: Task variables from Ansible
            gateway_config: Gateway configuration

        Returns:
            Tuple[ManagerRPCClient, Optional[Dict[str, Any]]]:
            (client, facts_dict) where client is the ManagerRPCClient instance and
            facts_dict contains socket/authkey/gateway_url facts if a new manager
            was spawned, or None if reusing an existing manager.
        """
        self._display.vvvv("Using experimental connection mode (Persistent Manager)")

        inventory_hostname = task_vars.get("inventory_hostname", "localhost")

        self._display.vvvv(f"Checking for existing persistent manager for host: {inventory_hostname}")

        # Resolve task-level env before computing the socket identity. REQUESTS_CA_BUNDLE
        # from environment: has higher precedence than inventory aap_ca_bundle and is
        # baked into the manager at spawn, so it must participate in reuse.
        _persistent_task_env: dict = {}
        for _env_block in self._task.environment or []:
            if isinstance(_env_block, dict):
                try:
                    _resolved = self._templar.template(_env_block)
                    if isinstance(_resolved, dict):
                        _persistent_task_env.update(_resolved)
                except Exception as _env_err:
                    self._display.vvvv(f"Could not resolve task environment block: {_env_err}")

        # Determine the expected socket path for the current credentials and TLS policy.
        # The socket filename encodes an identity hash, so a credential or trust-policy
        # change automatically causes a new manager to be spawned.
        socket_dir = Path(tempfile.gettempdir()) / "ansible_platform"
        expected_conn_info = ProcessManager.generate_connection_info(
            identifier=inventory_hostname,
            socket_dir=socket_dir,
            gateway_config=gateway_config,
            task_env=_persistent_task_env or None,
            manager_scope=str(os.getppid()),
        )
        expected_socket_path = expected_conn_info.socket_path
        meta_path = expected_socket_path + ".meta"

        self._display.vvvv(f"Expected socket path: {expected_socket_path}")

        # Discover an existing manager via its companion .meta file.
        # This replaces the old hostvars/ansible_facts approach so that
        # secrets are never surfaced in the task result.
        manager_found = False
        actual_authkey_b64 = None

        if Path(expected_socket_path).exists() and Path(meta_path).exists():
            try:
                with open(meta_path, "r") as _mf:
                    _meta = json.load(_mf)
                candidate_authkey = _meta.get("authkey_b64")
                if candidate_authkey and Path(expected_socket_path).is_socket():
                    manager_found = True
                    actual_authkey_b64 = candidate_authkey
                    self._display.vvvv(f"Found existing manager via meta file: {expected_socket_path}")
                else:
                    self._display.vvvv("Meta file present but socket invalid — will re-spawn")
            except Exception as _e:
                self._display.vvvv(f"Could not read meta file {meta_path}: {_e} — will spawn new manager")

        # Reuse existing manager if found.
        if manager_found and actual_authkey_b64:
            self._display.vv(f"Reusing existing persistent manager (host={inventory_hostname}, gateway={gateway_config.base_url})")
            try:
                authkey = base64.b64decode(actual_authkey_b64)
                client = ManagerRPCClient(gateway_config.base_url, str(expected_socket_path), authkey)
                self._display.vvvv(f"Connected to existing persistent manager: {expected_socket_path}")
                # Return None for facts — nothing secret goes into the result
                return client, None
            except Exception as e:
                self._display.warning(f"Failed to connect to existing manager: {e} — spawning new one")

        # Spawn new manager — reuse the connection info already generated above
        self._display.vv(f"Spawning new persistent manager (host={inventory_hostname}, gateway={gateway_config.base_url})")

        socket_path = expected_conn_info.socket_path
        authkey = expected_conn_info.authkey
        authkey_b64 = expected_conn_info.authkey_b64

        self._display.vvvv(f"Generated socket path: {socket_path}")

        # Clean up old socket if exists
        ProcessManager.cleanup_old_socket(socket_path)

        # Capture sys.path from parent to ensure child has same imports
        parent_sys_path = list(sys.path)

        # Get path to manager process script
        script_path = Path(__file__).parent.parent / "plugin_utils" / "manager" / "manager_process.py"

        # Spawn process.
        # Pass os.getppid() as owner_pid — action plugins run in forked workers,
        # so os.getppid() is the main ansible-playbook process PID.  The manager's
        # watchdog thread watches that PID and self-terminates when it exits.
        process = ProcessManager.spawn_manager_process(
            script_path=script_path,
            socket_path=socket_path,
            socket_dir=str(socket_dir),
            identifier=inventory_hostname,
            gateway_config=gateway_config,
            authkey_b64=authkey_b64,
            sys_path=parent_sys_path,
            owner_pid=os.getppid(),
            task_env=_persistent_task_env or None,
        )

        self._display.vv(f"Manager process spawned (pid={process.pid}, socket={socket_path})")
        self._display.vvvv(
            f"Manager logs: "
            f"error_log={socket_dir / f'manager_error_{inventory_hostname}.log'} "
            f"stderr_log={socket_dir / f'manager_stderr_{inventory_hostname}.log'}"
        )

        # Wait for process startup
        ProcessManager.wait_for_process_startup(socket_path=socket_path, socket_dir=socket_dir, identifier=inventory_hostname, process=process)

        # Verify socket file was created
        socket_file = Path(socket_path)
        if not socket_file.exists():
            raise RuntimeError(f"Manager process started but socket file not found: {socket_path}")

        # CRITICAL: Ensure socket_path is a string (Fedora/Path object compatibility)
        socket_path_str = str(socket_path)

        # Connect to newly spawned manager
        client = ManagerRPCClient(gateway_config.base_url, socket_path_str, authkey)

        # Track this task's manager
        self._display.vv(f"Connected to new persistent manager (socket={socket_path_str}, pid={process.pid})")

        # Write a companion .meta file so the callback plugin (and any other
        # process that didn't spawn the manager) can shut it down cleanly.
        # Secrets never flow through ansible_facts — the meta file is the
        # single source of truth for the authkey and PID.
        meta_path = socket_path_str + ".meta"
        try:
            with open(meta_path, "w") as _mf:
                json.dump({"pid": process.pid, "authkey_b64": authkey_b64, "gateway_url": gateway_config.base_url}, _mf)
            self._display.vvvv(f"Wrote manager meta file: {meta_path}")
        except Exception as _e:
            self._display.vvvv(f"Could not write manager meta file {meta_path}: {_e}")

        # Return None for facts — nothing secret goes into the task result
        return client, None

    def _get_documentation(self) -> str:
        """Auto-discover DOCUMENTATION from the sibling modules/ package.

        Uses MODULE_NAME to import plugins.modules.<MODULE_NAME> and return
        its DOCUMENTATION attribute.
        """
        if not self.MODULE_NAME:
            return ""
        parent_pkg = type(self).__module__.rsplit(".", 2)[0]  # ...plugins
        for candidate in (
            f"{parent_pkg}.modules.{self.MODULE_NAME}",
            f"ansible_collections.ansible.platform.plugins.modules.{self.MODULE_NAME}",
        ):
            try:
                mod = importlib.import_module(candidate)
                doc = getattr(mod, "DOCUMENTATION", None)
                if doc:
                    return doc
            except (ImportError, ModuleNotFoundError):
                continue
        return ""

    def _build_argspec_from_docs(self, documentation: str) -> dict:
        """
        Build argument spec from DOCUMENTATION string.

        Parses the YAML documentation and merges documentation fragments
        (e.g., ansible.platform.auth) before converting to ArgumentSpec format.

        Args:
            documentation: DOCUMENTATION string from module

        Returns:
            dict: ArgumentSpec dict suitable for ArgumentSpecValidator

        Raises:
            ValueError: If documentation cannot be parsed
        """
        try:
            doc_data = yaml.safe_load(documentation)
        except yaml.YAMLError as e:
            raise ValueError(f"Failed to parse DOCUMENTATION: {e}") from e

        # Merge fragments first, then module options so module's own options take precedence
        # (e.g. user module state choices merged/replaced/gathered/deleted override fragment's state)
        options = {}
        extends_fragments = doc_data.get("extends_documentation_fragment", [])
        if not isinstance(extends_fragments, list):
            extends_fragments = [extends_fragments]
        for fragment_name in extends_fragments:
            fragment_options = self._load_documentation_fragment(fragment_name)
            if fragment_options:
                options.update(fragment_options)
        options.update(doc_data.get("options", {}))

        for public_name, runtime_name in self._LEGACY_REFERENCE_FIELDS.items():
            spec = options.pop(public_name)
            options[runtime_name] = {
                **spec,
                "aliases": [public_name if alias == runtime_name else alias for alias in spec["aliases"]],
            }

        for field in self._NO_LOG_FIELDS:
            if field in options:
                options[field]["no_log"] = True

        self._normalize_nested_options(options)
        argspec = {
            "argument_spec": options,
            "mutually_exclusive": doc_data.get("mutually_exclusive", []) + list(self._MUTUALLY_EXCLUSIVE),
            "required_together": doc_data.get("required_together", []) + list(self._REQUIRED_TOGETHER),
            "required_one_of": doc_data.get("required_one_of", []) + list(self._REQUIRED_ONE_OF),
            "required_if": doc_data.get("required_if", []) + list(self._REQUIRED_IF),
        }

        return argspec

    @staticmethod
    def _normalize_nested_options(options: dict) -> None:
        """Translate documented suboptions into Ansible's runtime option spec."""
        for spec in options.values():
            suboptions = spec.pop("suboptions", None)
            if suboptions is not None:
                spec.setdefault("options", suboptions)
            if spec.get("options"):
                BaseResourceActionPlugin._normalize_nested_options(spec["options"])

    def _load_documentation_fragment(self, fragment_name: str) -> dict:
        """
        Load documentation fragment options.

        Args:
            fragment_name: Fragment name (e.g., 'ansible.platform.auth')

        Returns:
            dict: Options from fragment, or empty dict if not found
        """
        try:
            # Fragment name format: 'ansible.platform.auth' or 'auth'
            if "." in fragment_name:
                # Full collection path: 'ansible.platform.auth'
                parts = fragment_name.split(".")
                if len(parts) >= 3:
                    _collection = ".".join(parts[:-1])  # 'ansible.platform'
                    fragment = parts[-1]  # 'auth'
                else:
                    fragment = fragment_name
            else:
                # Just fragment name: 'auth'
                fragment = fragment_name

            # Try to load fragment from doc_fragments
            fragment_path = Path(__file__).parent.parent / "doc_fragments" / f"{fragment}.py"

            if fragment_path.exists():
                spec = importlib.util.spec_from_file_location(f"doc_fragment_{fragment}", fragment_path)
                if spec and spec.loader:
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)

                    # Get DOCUMENTATION from ModuleDocFragment class
                    if hasattr(module, "ModuleDocFragment"):
                        fragment_class = module.ModuleDocFragment
                        fragment_doc = getattr(fragment_class, "DOCUMENTATION", "")

                        if fragment_doc:
                            fragment_data = yaml.safe_load(fragment_doc)
                            return fragment_data.get("options", {})

            self._display.vvvv(f"Documentation fragment '{fragment_name}' not found, skipping")
            return {}

        except Exception as e:
            self._display.warning(f"Failed to load documentation fragment '{fragment_name}': {e}")
            return {}

    def _validate_data(self, data: dict, argspec: dict, direction: str) -> Any:
        """
        Validate data against argument spec.

        Uses Ansible's built-in ArgumentSpecValidator to validate
        both input (from playbook) and output (from manager).

        Args:
            data: Data dict to validate
            argspec: Argument specification
            direction: 'input' or 'output' (for error messages)

        Returns:
            Any: ValidationResult with validated_parameters and error_messages

        Raises:
            AnsibleError: If validation fails
        """
        self._display.vvvv(f"Creating ArgumentSpecValidator with argspec keys: {list(argspec.keys())}")

        # Create validator - pass all parameters as kwargs
        validator = ArgumentSpecValidator(
            argument_spec=argspec.get("argument_spec", {}),
            mutually_exclusive=argspec.get("mutually_exclusive"),
            required_together=argspec.get("required_together"),
            required_one_of=argspec.get("required_one_of"),
            required_if=argspec.get("required_if"),
            required_by=argspec.get("required_by"),
        )

        self._display.vvvv(f"Validating {direction} data with keys: {list(data.keys())}")

        # Validate
        result = validator.validate(data)

        # Check for errors
        if result.error_messages:
            error_msg = f"{direction.title()} validation failed: " + ", ".join(result.error_messages)
            raise AnsibleError(error_msg)

        self._display.vvvv(f"Validation successful for {direction}")
        return result

    def _get_play_id(self):
        """
        Get unique identifier for current play.

        Uses play name and hosts to create a unique ID.
        """
        task = self._task
        play = getattr(task, "_play", None)
        if play:
            play_name = getattr(play, "name", None) or "unknown"
            hosts = getattr(play, "hosts", [])
            hosts_str = ",".join(str(h) for h in hosts[:3])  # First 3 hosts for uniqueness
            play_id = f"{play_name}::{hosts_str}"
        else:
            play_id = "unknown_play"
        return play_id

    def _get_task_uuid(self, task_vars):
        """
        Get unique identifier for current task.

        Uses play name, task name, and hostname to create a unique ID.
        """
        task = self._task
        play = getattr(task, "_play", None)
        play_name = getattr(play, "name", None) or "unknown"
        task_name = getattr(task, "name", None) or getattr(task, "_uuid", None) or "unnamed"
        hostname = task_vars.get("inventory_hostname", "localhost")
        # Use task's internal UUID if available, otherwise construct one
        task_uuid = getattr(task, "_uuid", None) or f"{play_name}::{task_name}::{hostname}"
        return str(task_uuid)

    def cleanup(self, force: bool = False) -> None:
        """
        Called by Ansible after each task completes.

        Persistent managers are shut down by the platform_manager_cleanup
        callback plugin which fires v2_playbook_on_play_end in the main
        process — no task counting or file locking needed here.

        This method only handles ephemeral managers (direct mode), which
        must be torn down immediately after the single task that used them.
        """
        super().cleanup(force)

        # Ephemeral managers (direct / non-persistent mode): shut down now.
        if hasattr(self, "_client") and getattr(self._client, "_ephemeral", False):
            self._display.vv("Shutting down ephemeral manager (direct mode)")
            try:
                socket_path = getattr(self._client, "socket_path", None)
                if socket_path:
                    self._shutdown_manager_process(socket_path, ProcessManager)
            except Exception as e:
                self._display.warning(f"Failed to shutdown ephemeral manager: {e}")

    def _shutdown_manager_process(self, socket_path: str, ProcessManager: Any) -> None:
        """
        Shutdown a specific manager process.

        Args:
            socket_path: Socket path of the manager to shutdown
            ProcessManager: ProcessManager class for cleanup utilities
        """
        process_info = BaseResourceActionPlugin._spawned_processes.get(socket_path)

        # If not found in in-memory dict (e.g. this process didn't spawn the manager),
        # fall back to the companion .meta file written at spawn time.
        if not process_info:
            meta_path = str(socket_path) + ".meta"
            try:
                with open(meta_path, "r") as _mf:
                    meta = json.load(_mf)
                self._display.vvvv(f"Loaded manager meta from {meta_path}: pid={meta.get('pid')}")
                # Build a minimal process_info so the shutdown logic below can proceed.
                # We don't have the Popen object, so we wrap the raw PID instead.
                pid = meta.get("pid")
                if pid:

                    class _PidProxy:
                        """Thin proxy so process.poll/terminate/kill/wait work on a bare PID."""

                        def __init__(self, p):
                            self._pid = p

                        def poll(self):
                            try:
                                os.kill(self._pid, 0)
                                return None  # still running
                            except ProcessLookupError:
                                return 0
                            except PermissionError:
                                return None

                        def terminate(self):
                            try:
                                os.kill(self._pid, 15)  # SIGTERM
                            except ProcessLookupError:
                                pass

                        def kill(self):
                            try:
                                os.kill(self._pid, 9)  # SIGKILL
                            except ProcessLookupError:
                                pass

                        def wait(self, timeout=None):
                            deadline = time.monotonic() + (timeout or 30)
                            while time.monotonic() < deadline:
                                if self.poll() is not None:
                                    return 0
                                time.sleep(0.1)
                            raise subprocess.TimeoutExpired([], timeout)

                    process_info = {"process": _PidProxy(pid), "authkey_b64": meta.get("authkey_b64")}
                else:
                    self._display.vvvv(f"Meta file {meta_path} has no pid, cannot shut down manager")
                    return
            except FileNotFoundError:
                self._display.vvvv(f"Manager {socket_path} not in spawned processes and no meta file found — already gone")
                return
            except Exception as _e:
                self._display.vvvv(f"Could not read manager meta file {meta_path}: {_e}")
                return

        process = process_info["process"]
        authkey_b64 = process_info.get("authkey_b64")

        # Check if process is still running
        if process.poll() is None:
            self._display.vvvv(f"Manager process still running at {socket_path}, shutting down...")

            try:
                # Try graceful shutdown via RPC
                if authkey_b64 and Path(socket_path).exists():
                    try:
                        authkey = base64.b64decode(authkey_b64)
                        # CRITICAL: Ensure socket_path is a string (Fedora/Path object compatibility)
                        socket_path_str = str(socket_path)
                        client = ManagerRPCClient(process_info.get("gateway_url", ""), socket_path_str, authkey)
                        # Call shutdown method
                        try:
                            shutdown_result = client.shutdown_manager()
                            self._display.vvvv(f"Sent shutdown signal to manager at {socket_path}: {shutdown_result}")
                        except Exception as e:
                            self._display.vvvv(f"Shutdown RPC failed (manager may have already shut down): {e}")
                        finally:
                            client.close()
                    except Exception as e:
                        self._display.vvvv(f"Could not connect for graceful shutdown: {e}")

                # Wait for graceful shutdown (max 5 seconds)
                try:
                    process.wait(timeout=5)
                    self._display.vvvv(f"Manager process at {socket_path} shut down gracefully")
                except subprocess.TimeoutExpired:
                    self._display.warning(f"Manager process at {socket_path} did not shut down gracefully, forcing termination")
                    process.terminate()
                    time.sleep(1)
                    if process.poll() is None:
                        process.kill()
                        process.wait()
            except Exception as e:
                self._display.warning(f"Error shutting down manager at {socket_path}: {e}")
                # Force kill as fallback
                try:
                    if process.poll() is None:
                        process.kill()
                        process.wait()
                except Exception:
                    pass

        # Clean up socket file and companion meta file
        try:
            ProcessManager.cleanup_old_socket(socket_path)
            self._display.vvvv(f"Cleaned up socket file: {socket_path}")
        except Exception as e:
            self._display.vvvv(f"Could not clean up socket file {socket_path}: {e}")
        try:
            meta_path = str(socket_path) + ".meta"
            if Path(meta_path).exists():
                Path(meta_path).unlink()
                self._display.vvvv(f"Cleaned up manager meta file: {meta_path}")
        except Exception as e:
            self._display.vvvv(f"Could not clean up meta file: {e}")

        # Remove from tracking
        BaseResourceActionPlugin._spawned_processes.pop(socket_path, None)

    def _should_update(self, desired_data, current_data):
        """
        Return True if any explicitly-provided writable field differs between
        the desired task args and the current API state.

        Comparison rules:
        - Only fields that are present in BOTH desired_data and current_data
          are compared (fields missing from the API response are ignored).
        - Auth params, Ansible directives (state, new_name), and read-only
          fields (id, created, …) are excluded.
        - FK fields: when desired is a str but current is an int (i.e. the
          task supplied a name that the API stored as a resolved integer id),
          the comparison is skipped to avoid false positives.  The reverse
          (int desired, str current) is also skipped.  Additionally, when
          desired is a non-numeric str (a name) and current is a digit str
          (an int FK that from_api converted to str), the comparison is
          skipped — e.g. authenticator='my-auth' vs '3100'.
        - new_name: triggers an update only when it differs from the current name.
        - Dict/list fields are compared structurally, regardless of concrete
          container subclass.
        - Resource-specific JSON object fields compare dictionaries and JSON
          object strings using the same sorted-key representation.
        - Explicit nulls are ignored by default; composite import actions can
          opt in to treating a null as a change when the current value is set.
        """
        new_name = desired_data.get("new_name")
        if new_name and str(new_name) != str(current_data.get("name")):
            return True

        skip_keys = self._AUTH_PARAMS | self._ANSIBLE_DIRECTIVES | self._READ_ONLY_FIELDS | self._WRITE_ONLY_FIELDS

        for key, desired_val in desired_data.items():
            if key in skip_keys:
                continue
            if desired_val is None:
                explicit_fields = getattr(self, "_explicit_fields_to_send", None)
                if (
                    getattr(self, "_preserve_explicit_nulls_for_update", False)
                    and explicit_fields is not None
                    and key in explicit_fields
                    and current_data.get(key) is not None
                ):
                    return True
                continue
            if key not in current_data:
                # Field not returned by API — cannot compare, assume no change
                continue
            current_val = current_data[key]
            if should_omit_empty_update_string(key, desired_val, self._CLEARABLE_STRING_FIELDS):
                continue
            if key in self._NULLABLE_FK_FIELDS and desired_val == "":
                if current_val not in (None, ""):
                    return True
                continue
            if (
                key not in self._MUTABLE_FK_FIELDS
                and isinstance(desired_val, str)
                and not desired_val.isdigit()
                and not (desired_val == "" and self._CLEARABLE_STRING_FIELDS is not None and key in self._CLEARABLE_STRING_FIELDS)
                and (isinstance(current_val, str) and current_val.isdigit())
            ):
                continue
            if key in self._JSON_OBJECT_FIELDS:
                if canonical_json_object(desired_val) != canonical_json_object(current_val):
                    return True
                continue
            # Compare structured values by contents instead of stringifying
            # concrete subclasses such as Ansible's tagged dictionaries.
            if isinstance(desired_val, dict) and isinstance(current_val, dict):
                if desired_val != current_val:
                    return True
            # List comparison: order-insensitive for opted-in fields only,
            # order-sensitive (default) for everything else.
            elif isinstance(desired_val, list) and isinstance(current_val, list):
                if key in self._ORDER_INSENSITIVE_FIELDS:
                    # Opted-in: the API may return items in a different order
                    # (e.g. permissions come back alphabetically).
                    if sorted(str(x) for x in desired_val) != sorted(str(x) for x in current_val):
                        return True
                else:
                    # Default: order-sensitive (safer — preserves ordering
                    # semantics for fields like notification_addresses).
                    if desired_val != current_val:
                        return True
            # Same type: direct equality
            elif type(desired_val) is type(current_val):
                if desired_val != current_val:
                    return True
            else:
                # Coerce to string for cross-type scalars (e.g. int vs float)
                if str(desired_val) != str(current_val):
                    return True

        return False

    def _flat_result_compat_fields(self, manager_result: dict, operation: str) -> dict:
        """Return flat fields that the earlier module implementation exposed on this path.

        The earlier Controller helper returned only ``id`` for existing,
        unchanged, updated, and deleted resources. Create results retain
        ``name`` when the response supplies an identity field. The EDA
        helper returned ``id`` without ``name``.
        The earlier Gateway helper also returned identity aliases and selected
        metadata on create. The shipped Gateway team assignment list also
        copied the primary assignment's fields to the result root.
        """
        service = _api_version_registry().get_service_for_module(self.MODULE_NAME)
        if self.MODULE_NAME not in self._FLAT_RESULT_COMPAT_MODULES.get(service, ()):
            return {}
        if service == "gateway" and operation == "unchanged":
            # The shipped Gateway no-op result kept the resource nested.
            return {}
        task_args = getattr(self._task, "args", {})
        if isinstance(task_args, dict) and task_args.get("state") in {"enforced", "merged"}:
            # Gateway enforced writes add their shipped aliases when formatting the write response.
            return {}

        if self.MODULE_NAME == "role_team_assignment" and operation == "assignment_objects":
            # The shipped team assignment list copied the cleaned first assignment.
            # The receiving team's organization was added later as a lookup input.
            fields = {"id", "role_definition", "team", "team_ansible_id", "object_id", "object_ansible_id", "object_name", "object_type"}
            return {key: manager_result[key] for key in fields - self._EXCLUDED_RESULT_FIELDS if key in manager_result}

        if operation == "find" and self.MODULE_NAME not in self._FLAT_RESULT_EXISTS_MODULES.get(service, ()):
            return {}

        # The original assignment helpers had no flat update result.
        if service == "gateway" and operation == "update" and self.MODULE_NAME in {"authenticator_user", "role_team_assignment", "role_user_assignment"}:
            return {}

        fields = {"id"}
        if operation == "create":
            if service in {"gateway", "controller"}:
                fields.add("name")
            if service == "gateway":
                fields.update({"username", "identifier", "hostname"})
            if self.MODULE_NAME in {"authenticator_user", "role_team_assignment", "role_user_assignment"}:
                fields.add("summary_fields")

        # Gateway write results include selected response fields as flat-only outputs.
        if service == "gateway" and operation in {"create", "update"}:
            fields.update(self._EXTRA_RETURN_FIELDS)

        # The earlier EDA credential copy path returned only changed=True.
        copy_from = task_args.get("copy_from") if isinstance(task_args, dict) else None
        if service == "eda" and self.MODULE_NAME == "eda_credential" and operation in {"create", "update", "unchanged"} and copy_from:
            return {}

        # Controller's copy helper returned these fields instead of the
        # ordinary create name. Only copy modules with a previously supported copy option
        # can produce them, so include them only when the old helper emitted
        # them in its result data.
        if service == "controller" and operation == "create" and copy_from:
            fields = {"id", "copied", "copy_checks"}

        fields -= self._EXCLUDED_RESULT_FIELDS
        output = {key: manager_result[key] for key in fields if key in manager_result}
        if operation == "create" and service in {"gateway", "controller"} and "name" in fields:
            for identity_field in ("name", "username", "identifier", "hostname"):
                if identity_field in manager_result and identity_field not in self._EXCLUDED_RESULT_FIELDS:
                    output["name"] = manager_result[identity_field]
        return output

    def _format_resource_output(self, manager_result: dict, argspec: dict) -> Tuple[dict, dict]:
        """Format manager output for nested and flat module results.

        Args:
            manager_result: Resource data returned by the manager.
            argspec: Validated argument specification for the resource module.

        Returns:
            Tuple[dict, dict]: Validated resource fields and flat-only extra fields.
        """
        strip_from_resource = self._ANSIBLE_DIRECTIVES | (self._READ_ONLY_FIELDS - {"id"}) | {"changed"}
        argspec_fields = set(argspec.get("argument_spec", {}).keys())
        argspec_resource_fields = (argspec_fields - self._ANSIBLE_DIRECTIVES - self._EXTRA_RETURN_FIELDS) | {"id"} | self._PRESERVE_RESULT_ID_FIELDS
        argspec_resource_fields -= self._EXCLUDED_RESULT_FIELDS
        filtered = {k: v for k, v in manager_result.items() if k in argspec_resource_fields}
        # The API returns these URI lists as whitespace-separated strings. Split
        # them before Ansible's list validator can treat URI commas as separators.
        for field in self._SPACE_SEPARATED_LIST_FIELDS:
            value = filtered.get(field)
            if isinstance(value, str):
                filtered[field] = value.split() if value.strip() else None
        try:
            validation_result = self._validate_data(
                {k: v for k, v in filtered.items() if k in argspec_fields and k not in self._ANSIBLE_DIRECTIVES},
                argspec,
                "output",
            )
            validated_output = {k: v for k, v in validation_result.validated_parameters.items() if k in filtered}
            if "id" in filtered:
                validated_output["id"] = filtered["id"]
            for field in self._JSON_OBJECT_FIELDS | self._PRESERVE_OUTPUT_FIELDS | self._PRESERVE_RESULT_ID_FIELDS:
                if field in filtered:
                    validated_output[field] = filtered[field]
        except Exception:
            validated_output = filtered.copy()

        validated_output = {
            k: v
            for k, v in validated_output.items()
            if k not in strip_from_resource and not k.startswith("new_") and not (k.endswith("_id") and k != "id" and k not in self._PRESERVE_RESULT_ID_FIELDS)
        }
        for field in self._SPACE_SEPARATED_LIST_FIELDS:
            value = validated_output.get(field)
            if isinstance(value, list):
                match value:
                    case [single_value] if isinstance(single_value, str):
                        value = single_value
            if isinstance(value, str):
                validated_output[field] = value.split() if value.strip() else None

        flat_extra_fields = self._EXTRA_RETURN_FIELDS - self._EXCLUDED_RESULT_FIELDS
        extra_flat = {k: manager_result[k] for k in flat_extra_fields if k in manager_result and manager_result[k] is not None}
        return validated_output, extra_flat

    @staticmethod
    def _format_nested_resource_output(validated_output: dict, manager_result: dict) -> dict:
        """Build the nested resource result from the formatted API data.

        Subclasses can include documented read-only fields in this result.

        Args:
            validated_output: The fields already formatted for this resource.
            manager_result: The original resource data from the manager.

        Returns:
            dict: The nested resource result.
        """
        return validated_output

    def run(self, tmp: object = None, task_vars: Optional[dict] = None) -> dict:
        """
        Standard run() for resource action plugins.

        Subclasses that set MODEL_CLASS (and optionally LOOKUP_FIELD) get
        full CRUD idempotency for free — no need to override this method.

        State machine:
          present -> find by LOOKUP_FIELD; update if found, create if not
          absent -> find by LOOKUP_FIELD; delete if found, no-op if not
          exists -> find; return exists=True/False without changes
          enforced -> find; merge declared fields; update or create
          check_mode is honoured for create / update / delete

        Args:
            tmp: Temporary directory (deprecated, unused)
            task_vars: Task variables from Ansible

        Returns:
            dict: Ansible result dictionary
        """
        if self.MODEL_CLASS is None:
            raise AnsibleError("%s must set MODEL_CLASS or override run()" % type(self).__name__)

        # Preparation can fail before _prepare_action() returns a result.
        # Keep a valid Ansible result available so the exception handler does
        # not mask the original validation, documentation, or connection error.
        result = {}
        try:
            prepared = self._prepare_action(tmp, task_vars)
            result = prepared["result"]
            argspec = prepared["argspec"]
            validated_params = prepared["validated_params"]
            resource_data = prepared["resource_data"]
            _write_only_data = prepared["write_only_data"]
            manager = prepared["manager"]

            # ---- build resource object -------------------------------------
            resource = self._build_resource(resource_data)

            # Allow subclasses to resolve lookup-by-id or other mutations.
            self._resolve_lookup(resource, resource_data, validated_params)

            operation = self._detect_operation(validated_params)
            state = validated_params.get("state", "present")
            lookup_val = getattr(resource, self.LOOKUP_FIELD, None)

            # ---- state: exists (read-only) ----------------------------------
            if state == "exists":
                try:
                    find_result = self._find_existing_resource(manager, resource_data)
                    exists = bool(find_result and find_result.get("id"))
                except Exception as exc:
                    if not (self._is_resource_not_found(exc) or self._is_resource_scope_mismatch(exc)):
                        raise
                    find_result, exists = {}, False
                flat_fields, extra_flat = self._format_resource_output(find_result, argspec) if exists else ({}, {})
                compat_flat = self._flat_result_compat_fields({**find_result, **flat_fields, **extra_flat}, "find") if exists else {}
                result.update(
                    {
                        **compat_flat,
                        "changed": False,
                        "failed": False,
                        "exists": exists,
                        self.MODULE_NAME: self._format_nested_resource_output(flat_fields, find_result) if exists else {},
                    }
                )
                return result

            omitted_defaults = set()
            if state == "present":
                option_specs = argspec.get("argument_spec", {})
                for field in self._DEFAULT_FIELDS_TO_OMIT_ON_UPDATE:
                    option_names = (field, *option_specs.get(field, {}).get("aliases", ()))
                    explicitly_null = field in resource_data and resource_data[field] is None
                    if not explicitly_null and all(self._task.args.get(name) is None for name in option_names):
                        omitted_defaults.add(field)
            text_reset_only = False
            # ---- present: idempotent create (find -> compare ->  update only if changed) -----
            if operation == "create" and state == "present":
                find_result = None
                try:
                    find_result = self._find_existing_resource(manager, resource_data)
                except Exception as exc:
                    if not self._is_resource_not_found(exc):
                        raise

                if not find_result or not find_result.get("id"):
                    rename_target = validated_params.get("new_name")
                    current_name = resource_data.get(self.LOOKUP_FIELD)
                    if rename_target and str(rename_target) != str(current_name):
                        alternate_data = self._rename_lookup_data(resource_data, rename_target)
                        try:
                            find_result = self._find_existing_resource(manager, alternate_data)
                        except Exception as exc:
                            if not self._is_resource_not_found(exc):
                                raise
                        if find_result and find_result.get("id"):
                            lookup_val = find_result.get(self.LOOKUP_FIELD)
                            if lookup_val != rename_target:
                                raise AnsibleError(f"Could not verify the rename target {rename_target!r}")
                            resource_data[self.LOOKUP_FIELD] = lookup_val

                if find_result and find_result.get("id"):
                    desired_update = {key: value for key, value in resource_data.items() if key not in omitted_defaults}
                    if not self._should_update(desired_update, find_result):
                        flat_fields, extra_flat = self._format_resource_output(find_result, argspec)
                        compat_flat = self._flat_result_compat_fields({**find_result, **flat_fields, **extra_flat}, "unchanged")
                        # Nothing changed — return current state without touching API
                        result.update(
                            {
                                **compat_flat,
                                "changed": False,
                                "failed": False,
                                self.MODULE_NAME: self._format_nested_resource_output(flat_fields, find_result),
                            }
                        )
                        return result
                    operation = "update"
                    resource.id = find_result["id"]

            # ---- absent: find by lookup field to get id --------------------
            if operation == "delete" and not getattr(resource, "id", None):
                try:
                    find_result = self._find_existing_resource(manager, resource_data)
                    if find_result and find_result.get("id"):
                        resource.id = find_result["id"]
                    else:
                        result.update(
                            {
                                "changed": False,
                                "failed": False,
                                self.MODULE_NAME: {"state": "absent"},
                                "msg": "%s '%s' does not exist (already absent)" % (self.MODULE_NAME, lookup_val),
                            }
                        )
                        return result
                except Exception as exc:
                    if not (self._is_resource_not_found(exc) or self._is_resource_scope_mismatch(exc)):
                        raise
                    result.update(
                        {
                            "changed": False,
                            "failed": False,
                            self.MODULE_NAME: {"state": "absent"},
                            "msg": "%s '%s' does not exist (already absent)" % (self.MODULE_NAME, lookup_val),
                        }
                    )
                    return result

            # ---- enforced: find -> merge declared fields -> update/create ----
            if operation == "enforced":
                argspec_fields = set(argspec.get("argument_spec", {}).keys())
                try:
                    find_result = self._find_existing_resource(manager, resource_data)
                except Exception as exc:
                    if not self._is_resource_not_found(exc):
                        raise
                    find_result = None
                if find_result and find_result.get("id"):
                    merged = {}
                    for k in argspec_fields:
                        if k in self._AUTH_PARAMS:
                            continue
                        if k in validated_params:
                            merged[k] = validated_params[k]
                        elif k == self.LOOKUP_FIELD:
                            merged[k] = find_result.get(k) or lookup_val
                        else:
                            merged[k] = None
                    for ro in self._READ_ONLY_FIELDS:
                        if ro in find_result:
                            merged[ro] = find_result[ro]
                    merged.setdefault(self.LOOKUP_FIELD, lookup_val)
                    # The comparison must account for the same omitted fields that
                    # the API transform clears during an enforced update.
                    fields_to_clear = {
                        field for field in self._ENFORCED_EMPTY_STRING_FIELDS if merged.get(field) is None and find_result.get(field) not in (None, "")
                    }
                    needs_null_reset = any(merged.get(field) is None and find_result.get(field) is not None for field in self._ENFORCED_NULL_FIELDS)
                    supplied_fields_changed = self._should_update(merged, find_result)
                    if not fields_to_clear and not needs_null_reset and not supplied_fields_changed:
                        flat_fields, extra_flat = self._format_resource_output(find_result, argspec)
                        compat_flat = self._flat_result_compat_fields({**find_result, **flat_fields, **extra_flat}, "update")
                        result.update(
                            {
                                **compat_flat,
                                "changed": False,
                                "failed": False,
                                self.MODULE_NAME: self._format_nested_resource_output(flat_fields, find_result),
                            }
                        )
                        return result
                    text_reset_only = not supplied_fields_changed and not needs_null_reset
                    if text_reset_only:
                        # Send the verified clears explicitly without triggering other
                        # legacy null resets on a path that previously did no write.
                        merged.update(dict.fromkeys(fields_to_clear, ""))
                    model_fields = {field.name for field in fields(resource) if field.init}
                    resource = self._build_resource({key: value for key, value in merged.items() if key in model_fields})
                    operation = "update"
                else:
                    operation = "create"

            if operation in self._UNSUPPORTED_OPERATIONS:
                raise AnsibleError(f"{self.MODULE_NAME} does not support the {operation} operation")

            # ---- check mode ------------------------------------------------
            ansible_data = self._build_ansible_data(resource, validated_params, operation)
            if operation == "update" and getattr(self, "_preserve_explicit_nulls_for_update", False):
                explicit_fields = getattr(self, "_explicit_fields_to_send", None)
                explicit_nulls = sorted(
                    field for field in explicit_fields or () if field in validated_params and validated_params[field] is None and field in ansible_data
                )
                if explicit_nulls:
                    ansible_data["_platform_explicit_nulls"] = explicit_nulls
            if operation == "update":
                for field in omitted_defaults:
                    ansible_data.pop(field, None)
            if operation == "update" and state == "enforced" and not text_reset_only:
                ansible_data["_platform_enforced"] = True

            if self._task.check_mode and operation in ("create", "update", "delete"):
                if operation == "delete":
                    resource_id = getattr(resource, "id", None)
                    resource_output = {"state": "absent"}
                    if resource_id is not None:
                        resource_output["id"] = resource_id
                    result.update(
                        {
                            "changed": bool(resource_id),
                            "failed": False,
                            self.MODULE_NAME: resource_output,
                        }
                    )
                else:
                    resource_id = getattr(resource, "id", None)
                    result.update(
                        {
                            "changed": True,
                            "failed": False,
                            self.MODULE_NAME: {
                                self.LOOKUP_FIELD: lookup_val,
                                "id": resource_id,
                            },
                        }
                    )
                    service = _api_version_registry().get_service_for_module(self.MODULE_NAME)
                    # Only legacy present updates exposed a flat ID in check mode.
                    if state == "present" and operation == "update" and self.MODULE_NAME in self._FLAT_RESULT_CHECK_MODE_UPDATE_MODULES.get(service, ()):
                        if resource_id is not None:
                            result["id"] = resource_id
                return result

            # ---- execute ---------------------------------------------------
            self._pre_execute_hook(ansible_data, _write_only_data, validated_params, operation)
            try:
                manager_result = manager.execute(
                    operation=operation,
                    module_name=self.MODULE_NAME,
                    ansible_data=ansible_data,
                )
            except ValueError as exc:
                if operation == "find" and self._is_resource_not_found(exc):
                    result.update(
                        {
                            "changed": False,
                            "failed": False,
                            self.MODULE_NAME: {},
                            "exists": False,
                            "msg": "%s '%s' does not exist" % (self.MODULE_NAME, lookup_val),
                        }
                    )
                    return result
                if operation == "delete" and self._is_resource_scope_mismatch(exc):
                    result.update(
                        {
                            "changed": False,
                            "failed": False,
                            self.MODULE_NAME: {"state": "absent"},
                            "msg": "%s '%s' does not exist in the requested scope (already absent)" % (self.MODULE_NAME, lookup_val),
                        }
                    )
                    return result
                raise

            # ---- build clean result ----------------------------------------
            validated_output, extra_flat = self._format_resource_output(manager_result, argspec)
            compat_flat = self._flat_result_compat_fields({**manager_result, **validated_output, **extra_flat}, operation)
            if operation in {"create", "update"} and self.MODULE_NAME in self._FLAT_RESULT_GATEWAY_WRITE_MODULES:
                # Copy the returned resource fields, excluding connection options and
                # input-only values such as Controller organization settings.
                input_only = self._AUTH_PARAMS | self._WRITE_ONLY_FIELDS
                compat_flat.update({key: value for key, value in validated_output.items() if key not in input_only})
                compat_flat.update(extra_flat)

            result.update(
                {
                    "changed": manager_result.get("changed", False),
                    "failed": False,
                    # ----------------------------------------------------------------
                    # Use result.<module_name>.<field> to read resource values.
                    # ----------------------------------------------------------------
                    self.MODULE_NAME: self._format_nested_resource_output(validated_output, manager_result),
                    **compat_flat,
                }
            )

            if operation == "find":
                result["exists"] = bool(validated_output.get("id"))

        except Exception as exc:
            self._display.vvv("Error in %s action plugin: %s" % (self.MODULE_NAME, exc))
            result["failed"] = True
            result["msg"] = str(exc)
            if self._display.verbosity >= 3:
                result["exception"] = traceback.format_exc()

        return result

    def _detect_operation(self, args: dict) -> str:
        """
        Detect operation type from arguments (CRUD-aligned state).

        Args:
            args: Module arguments

        Returns:
            str: Operation name ('create', 'update', 'delete', 'find', 'enforced').
            'enforced' is handled by the action plugin (find then merge and create/update).
        """
        state = args.get("state", "present")

        if state in ("absent", "deleted"):
            return "delete"
        elif state == "present":
            if args.get("id"):
                return "update"
            return "create"
        elif state in ("exists", "find", "gathered"):
            return "find"
        elif state in ("enforced", "merged"):
            return "enforced"
        else:
            raise AnsibleError(f"Unknown state: {state}")
