#!/usr/bin/env python
# -*- coding: utf-8 -*-

# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Action plugin for ansible.platform.rulebook_activation module.

Rulebook activations support create, update, delete, enable, disable, and
restart operations. Create/update/delete go through manager.execute() for
request transformation and API access. For existing activations, the action
uses the API transform to compare requested update fields before dispatch,
so unchanged inputs skip the update in normal and check mode.
Enable/disable/restart are custom sub-actions with no create/update/delete
shape, so they use manager.direct_request() against their sub-endpoints,
the same pattern plugins/action/workflow_approval.py uses for approve/deny.
"""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import traceback
from dataclasses import asdict
from dataclasses import fields as dataclass_fields
from typing import Any, Dict, Optional

from ansible.errors import AnsibleError
from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.rulebook_activation import AnsibleRulebookActivation
from ansible_collections.ansible.platform.plugins.plugin_utils.api.eda.v1.rulebook_activation import (
    RulebookActivationTransformMixin_v1,
)
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.retry import RetryConfig
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import build_endpoint_request

# Restart/enable/disable are non-idempotent POSTs: retrying a lost response
# could double-execute the action, so they disable the manager's default
# transient-failure retries.
_NO_RETRY = RetryConfig(max_attempts=1)

_ANSIBLE_MODEL_FIELDS = frozenset(f.name for f in dataclass_fields(AnsibleRulebookActivation))


class ActionModule(BaseResourceActionPlugin):
    """Action plugin for rulebook_activation module."""

    MODULE_NAME = "rulebook_activation"
    MODEL_CLASS = AnsibleRulebookActivation
    _MUTUALLY_EXCLUSIVE = [["rule_engine_credential", "rule_engine_credential_id"]]

    _LEGACY_REFERENCE_FIELDS = {
        "project": "project_name",
        "rulebook": "rulebook_name",
        "decision_environment": "decision_environment_name",
        "awx_token": "awx_token_name",
        "organization": "organization_name",
    }

    def _prepare_action(self, tmp: object = None, task_vars: Optional[dict] = None) -> dict:
        """Normalize the legacy enabled parameter to the platform state model."""
        prepared = super()._prepare_action(tmp, task_vars)
        params = prepared["validated_params"]
        enabled = params.pop("enabled", None)
        prepared["resource_data"].pop("enabled", None)
        self._legacy_enabled_provided = enabled is not None
        if enabled is not None:
            mapped_state = "enabled" if enabled else "disabled"
            explicit_state = self._task.args.get("state")
            if explicit_state == "absent":
                mapped_state = "absent"
            elif explicit_state not in (None, "present", mapped_state):
                raise AnsibleError("enabled cannot be combined with state=%s" % explicit_state)
            params["state"] = mapped_state
            prepared["resource_data"]["state"] = mapped_state
        return prepared

    def run(self, tmp: object = None, task_vars: Optional[Dict[str, Any]] = None) -> dict:
        """Execute rulebook activation management.

        Handles the full lifecycle: create, update, delete, enable,
        disable, and restart operations.

        Args:
            tmp: Deprecated parameter.
            task_vars: Task variables dictionary.

        Returns:
            dict: Ansible result dictionary.
        """
        if task_vars is None:
            task_vars = {}

        result = {}
        try:
            prepared = self._prepare_action(tmp, task_vars)
            result = prepared["result"]
            manager = prepared["manager"]
            params = prepared["validated_params"]
            name = params.get("name")
            new_name = params.get("new_name")
            state = params.get("state", "present")
            restart = params.get("restart", False)

            if restart:
                return self._handle_restart(manager, name, result)

            existing = self._find_activation(manager, name)

            if state == "absent":
                return self._handle_absent(manager, name, existing, result)

            if state in ("enabled", "disabled") and existing:
                has_update_fields = self._has_activation_update_fields(prepared["argspec"]["argument_spec"])
                if has_update_fields and state == "enabled" and not existing.get("is_enabled"):
                    # Keep the activation disabled until the requested configuration is saved.
                    update_result = self._handle_create_or_update(manager, params, "disabled", name, new_name, existing, result)
                    update_changed = update_result["changed"]
                    updated_activation = {**existing, **update_result[self.MODULE_NAME]}
                    result = self._handle_state_transition(manager, state, updated_activation, update_result)
                    result["changed"] = update_changed or result["changed"]
                    return result

                state_result = self._handle_state_transition(manager, state, existing, result)
                if has_update_fields:
                    state_changed = state_result.get("changed", False)
                    existing_after_state = dict(existing)
                    if state_changed:
                        existing_after_state["is_enabled"] = state == "enabled"
                    result = self._handle_create_or_update(manager, params, state, name, new_name, existing_after_state, state_result)
                    result["changed"] = state_changed or result.get("changed", False)
                return result

            return self._handle_create_or_update(manager, params, state, name, new_name, existing, result)

        except Exception as e:
            self._display.vvv("Error in %s action plugin: %s" % (self.MODULE_NAME, e))
            result["failed"] = True
            result["msg"] = str(e)
            if self._display.verbosity >= 3:
                result["exception"] = traceback.format_exc()

        return result

    def _has_activation_update_fields(self, argument_spec: dict) -> bool:
        """Return whether state was combined with explicit CRUD fields."""
        ignored = {"enabled", "name", "state", "restart"}
        aliases = {alias: name for name, spec in argument_spec.items() for alias in spec.get("aliases", [])}
        for field in self._task.args:
            runtime_field = aliases.get(field, self._LEGACY_REFERENCE_FIELDS.get(field, field))
            if runtime_field in _ANSIBLE_MODEL_FIELDS and runtime_field not in ignored:
                return True
        return False

    def _find_activation(self, manager: Any, name: Optional[str]) -> Optional[dict]:
        """Find an existing activation by name.

        Args:
            manager: The platform manager client.
            name: Name of the activation to find.

        Returns:
            Optional[dict]: The activation data if found, None otherwise.
        """
        try:
            find_result = manager.execute(
                operation="find",
                module_name=self.MODULE_NAME,
                ansible_data={"name": name},
            )
            if find_result and find_result.get("id"):
                return find_result
        except ValueError as e:
            if "not found" not in str(e).lower() and "404" not in str(e):
                raise
        return None

    def _handle_restart(self, manager: Any, name: Optional[str], result: dict) -> dict:
        """Handle restart operation.

        Args:
            manager: The platform manager client.
            name: Activation name.
            result: Result dict to update.

        Returns:
            dict: Updated result.
        """
        existing = self._find_activation(manager, name)
        if not existing:
            raise AnsibleError("Cannot restart activation that does not exist: %s" % name)
        if self._task.check_mode:
            result.update({"changed": True, "failed": False, self.MODULE_NAME: existing})
            return result
        operation = RulebookActivationTransformMixin_v1.get_endpoint_operations()["restart"]
        endpoint, payload = build_endpoint_request(operation, {"id": existing["id"]})
        if payload:
            manager.direct_request(operation.method, endpoint, data=payload, retry_config=_NO_RETRY)
        else:
            manager.direct_request(operation.method, endpoint, retry_config=_NO_RETRY)
        result.update(
            {
                "changed": True,
                "failed": False,
                self.MODULE_NAME: existing,
                "id": existing["id"],
            }
        )
        return result

    def _handle_absent(self, manager: Any, name: Optional[str], existing: Optional[dict], result: dict) -> dict:
        """Handle state=absent (delete) via the generic delete operation.

        Args:
            manager: The platform manager client.
            name: Activation name.
            existing: Existing activation data or None.
            result: Result dict to update.

        Returns:
            dict: Updated result.
        """
        if not existing:
            result.update(
                {
                    "changed": False,
                    "failed": False,
                    self.MODULE_NAME: {"state": "absent"},
                    "msg": "%s '%s' does not exist (already absent)" % (self.MODULE_NAME, name),
                }
            )
            return result
        if self._task.check_mode:
            result.update(
                {
                    "changed": True,
                    "failed": False,
                    self.MODULE_NAME: {"state": "absent", "id": existing["id"]},
                }
            )
            return result
        manager.execute(
            operation="delete",
            module_name=self.MODULE_NAME,
            ansible_data={"id": existing["id"], "name": name},
        )
        result.update(
            {
                "changed": True,
                "failed": False,
                self.MODULE_NAME: {"state": "absent", "id": existing["id"]},
                "id": existing["id"],
            }
        )
        return result

    def _handle_state_transition(self, manager: Any, state: str, existing: dict, result: dict) -> dict:
        """Handle enable/disable state transition on existing activation.

        These are custom sub-actions (POST .../enable/ or .../disable/) with
        no create/update shape, so they call the API directly the same way
        plugins/action/workflow_approval.py handles approve/deny.

        Args:
            manager: The platform manager client.
            state: Desired state ('enabled' or 'disabled').
            existing: Existing activation data.
            result: Result dict to update.

        Returns:
            dict: Updated result.
        """
        is_enabled = existing.get("is_enabled", False)
        need_enable = state == "enabled" and not is_enabled
        need_disable = state == "disabled" and is_enabled

        if need_enable or need_disable:
            if self._task.check_mode:
                result.update({"changed": True, "failed": False, self.MODULE_NAME: existing})
                return result
            operation_name = "enable" if need_enable else "disable"
            operation = RulebookActivationTransformMixin_v1.get_endpoint_operations()[operation_name]
            endpoint, payload = build_endpoint_request(operation, {"id": existing["id"]})
            if payload:
                manager.direct_request(operation.method, endpoint, data=payload, retry_config=_NO_RETRY)
            else:
                manager.direct_request(operation.method, endpoint, retry_config=_NO_RETRY)
            activation_result = dict(existing)
            activation_result["is_enabled"] = state == "enabled"
            result.update(
                {
                    "changed": True,
                    "failed": False,
                    self.MODULE_NAME: activation_result,
                }
            )
            if getattr(self, "_legacy_enabled_provided", False):
                result["id"] = existing["id"]
            return result

        result.update(
            {
                "changed": False,
                "failed": False,
                self.MODULE_NAME: existing,
            }
        )
        if getattr(self, "_legacy_enabled_provided", False):
            result["id"] = existing["id"]
        return result

    def _handle_create_or_update(
        self,
        manager: Any,
        params: dict,
        state: str,
        name: Optional[str],
        new_name: Optional[str],
        existing: Optional[dict],
        result: dict,
    ) -> dict:
        """Create or update an activation via manager.execute().

        This method translates the Ansible-level 'state' into the API's
        'is_enabled' field, decides create vs. update, and skips an update
        when the transformed API fields already match the existing activation.
        Creation-only references are omitted on update. AWX tokens and event
        streams remain supported update fields; event-stream mappings are
        resolved against the activation's current rulebook.

        Args:
            manager: The platform manager client.
            params: Validated module parameters.
            state: Desired state.
            name: Current activation name.
            new_name: New name for rename (or None).
            existing: Existing activation data or None.
            result: Result dict to update.

        Returns:
            dict: Updated result.
        """
        check_name = new_name if new_name else name

        # validated_params also carries auth options (gateway_hostname, ...)
        # that must never reach AnsibleRulebookActivation(**ansible_data).
        ansible_data = {k: v for k, v in params.items() if k in _ANSIBLE_MODEL_FIELDS}
        ansible_data["is_enabled"] = state != "disabled"
        ansible_data.pop("restart", None)

        operation = "create"
        if existing:
            ansible_data["id"] = existing["id"]
            operation = "update"
            for create_only_field in (
                "project_name",
                "rulebook_name",
                "decision_environment_name",
                "organization_name",
            ):
                ansible_data.pop(create_only_field, None)

            # These defaults are needed when creating an activation, but
            # applying them to every PATCH would overwrite values the caller
            # did not ask to change.
            for defaulted_field in ("restart_policy", "log_level", "enable_persistence", "restart_on_project_update"):
                if defaulted_field not in self._task.args:
                    ansible_data.pop(defaulted_field, None)

            if params.get("event_streams") is not None:
                # event_streams are converted to source_mappings by the
                # transform, which needs a rulebook ID even when the caller
                # only changes the stream mapping.
                rulebook_id = existing.get("rulebook_id")
                if rulebook_id is None:
                    raise AnsibleError("Cannot update event_streams because the existing activation has no rulebook ID")
                ansible_data["rulebook_id"] = rulebook_id

            if not self._activation_update_differs(manager, ansible_data, existing):
                result.update(
                    {
                        "changed": False,
                        "failed": False,
                        self.MODULE_NAME: existing,
                        "id": existing["id"],
                    }
                )
                return result

        if self._task.check_mode:
            result.update(
                {
                    "changed": True,
                    "failed": False,
                    self.MODULE_NAME: {"name": check_name},
                }
            )
            return result

        api_result = manager.execute(
            operation=operation,
            module_name=self.MODULE_NAME,
            ansible_data=ansible_data,
        )

        changed = api_result.pop("changed", True)
        result.update(
            {
                "changed": changed,
                "failed": False,
                self.MODULE_NAME: api_result,
                "id": api_result.get("id"),
            }
        )
        return result

    @staticmethod
    def _activation_update_differs(manager: Any, ansible_data: dict, existing: dict) -> bool:
        """Compare the requested API update fields with the existing activation.

        Transforming first makes references comparable as IDs and applies API
        field aliases such as ``extra_vars`` to ``extra_var``.
        """
        ansible_instance = AnsibleRulebookActivation(**ansible_data)
        api_data = RulebookActivationTransformMixin_v1.from_ansible_data(ansible_instance, {"manager": manager, "operation": "update"})
        desired = asdict(api_data)
        update_fields = RulebookActivationTransformMixin_v1.get_endpoint_operations()["update"].fields

        for field in update_fields:
            desired_value = desired.get(field)
            if desired_value is None:
                continue
            if ActionModule._normalize_for_update_comparison(desired_value) != ActionModule._normalize_for_update_comparison(existing.get(field)):
                return True
        return False

    @staticmethod
    def _normalize_for_update_comparison(value: Any) -> Any:
        """Normalize ID representations before comparing API and Ansible data."""
        if isinstance(value, dict):
            return {key: ActionModule._normalize_for_update_comparison(item) for key, item in value.items()}
        if isinstance(value, list):
            return [ActionModule._normalize_for_update_comparison(item) for item in value]
        if isinstance(value, str) and value.isdigit():
            return int(value)
        return value
