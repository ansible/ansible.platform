#!/usr/bin/env python
# -*- coding: utf-8 -*-

# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Action plugin for ansible.platform.user module."""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

from typing import Any

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.user import AnsibleUser

# Name of the Platform Auditor role definition in the Gateway API.
_PLATFORM_AUDITOR_ROLE = "Platform Auditor"


class ActionModule(BaseResourceActionPlugin):
    """Action plugin for the user module."""

    MODULE_NAME = "user"
    MODEL_CLASS = AnsibleUser
    _ENFORCED_EMPTY_STRING_FIELDS = frozenset({"email", "first_name", "last_name"})
    LOOKUP_FIELD = "username"

    # These fields are removed from the resource payload. Password is excluded
    # from comparison because the API returns "$encrypted$", not plaintext.
    _WRITE_ONLY_FIELDS = frozenset({"update_secrets", "password", "is_platform_auditor"})
    _NO_LOG_FIELDS = frozenset({"password"})

    # Deprecated argspec fields: emit a warning and strip before processing.
    _DEPRECATED_FIELDS = {
        "authenticators": (
            "The 'authenticators' parameter is deprecated. Use 'associated_authenticators' instead.",
            "4.0.0",
        ),
        "authenticator_uid": (
            "The 'authenticator_uid' parameter is deprecated. Use 'associated_authenticators' instead.",
            "4.0.0",
        ),
    }

    def _resolve_lookup(self, resource: Any, resource_data: dict, validated_params: dict) -> None:
        """Treat a numeric username string as an ID-based lookup.

        When ``username`` is a digit string (e.g. ``username: "{{ user.id }}"``),
        set ``resource.id`` so the manager can find the user by primary key
        and restore the real username from the API response afterwards.

        Args:
            resource: The AnsibleUser instance just built.
            resource_data: The filtered dict used to build *resource*.
            validated_params: Full validated input parameters.
        """
        if str(getattr(resource, "username", "")).isdigit():
            resource.id = int(resource.username)
            resource_data["id"] = resource.id

    def _build_ansible_data(self, resource: Any, validated_params: dict, operation: str) -> dict:
        """Build ansible_data from explicitly-provided task parameters only.

        AnsibleUser.__post_init__ sets ``organizations=[]`` for any instance
        where organizations was not supplied.  Using ``asdict(resource)`` would
        therefore send ``organizations: []`` on every task, silently clearing
        the user's organization memberships.  This override sends only the
        fields the operator actually specified in the task, preventing
        unintended side-effects from default values in the dataclass.

        Args:
            resource: The AnsibleUser instance.
            validated_params: Full validated input parameters.
            operation: The resolved operation string.

        Returns:
            dict: Only the fields present in the task args, plus ``id`` if set.
        """
        data = {k: getattr(resource, k) for k in validated_params if hasattr(resource, k)}
        if getattr(resource, "id", None) is not None:
            data["id"] = resource.id
        return data

    def _should_update(self, desired_data: dict, current_data: dict) -> bool:
        """Force an update when update_secrets=True and a password is provided.

        Matches stable-2.6: update_secrets=True always triggers a PATCH (so the
        password is re-sent every run); update_secrets=False only patches when
        other fields actually changed (idempotent).
        """
        if super()._should_update(desired_data, current_data):
            return True
        raw = self._task.args.get("update_secrets", True)
        update_secrets = raw if isinstance(raw, bool) else str(raw).lower() not in ("false", "no", "0")
        if update_secrets and self._task.args.get("password"):
            return True
        return False

    def _pre_execute_hook(self, ansible_data: dict, write_only_data: dict, validated_params: dict, operation: str) -> None:
        """Re-inject the password into ansible_data just before manager.execute().

        The ``password`` field flows through the base class as follows:
          1. ``password`` is in _WRITE_ONLY_FIELDS, so the base class strips
             it from ansible_data and places it in write_only_data
          2. This hook is called just before manager.execute()
          3. We re-inject password from write_only_data into ansible_data
             for create/update operations so it's included in the API payload

        _pre_execute_hook is only called when a PATCH/POST is already happening
        (either other fields changed or update_secrets forced it), so including
        password here is always correct (stable-2.6 behaviour).

        Note: ansible_data.pop("password") below is a no-op because the base
        class already stripped it into write_only_data. Kept for defensive
        safety in case the base class flow changes.
        """
        ansible_data.pop("password", None)

        password = write_only_data.get("password")
        if not password:
            return

        if operation in ("create", "update"):
            # _should_update controls whether a PATCH/POST happens at all;
            # once here, always include the password.
            ansible_data["password"] = password
            if operation == "update":
                raw_update_secrets = validated_params.get("update_secrets", True)
                update_secrets = raw_update_secrets if isinstance(raw_update_secrets, bool) else str(raw_update_secrets).lower() not in ("false", "no", "0")
                if update_secrets:
                    # The API returns only an encrypted placeholder, so the
                    # client's generic idempotency check cannot compare it to
                    # the new plaintext password. Preserve the action plugin's
                    # explicit request to reset the secret through the client.
                    ansible_data["_platform_force_update"] = True

    def _handle_platform_auditor(self, result: dict, is_platform_auditor_desired: bool) -> None:
        """Manage the Platform Auditor role assignment for a user.

        ``is_platform_auditor`` is a computed, read-only field on the user
        object — it reflects whether the user has a role_user_assignment for
        the "Platform Auditor" role definition.  Direct PATCH to the user
        endpoint cannot change it; role assignments must be created or deleted
        instead.  This mirrors the stable-2.6 module behaviour.

        Args:
            result: The result dict from the main user CRUD (modified in-place).
            is_platform_auditor_desired: True to grant auditor, False to revoke.
        """
        manager = self._client
        if manager is None:
            return

        user_id = result.get("id")
        if not user_id:
            return

        try:
            # Resolve the Platform Auditor role definition ID.
            role_def_id = manager.lookup_resource_id("role_definitions", "name", _PLATFORM_AUDITOR_ROLE)
            if not role_def_id:
                return

            # Check whether a role_user_assignment already exists for this
            # user + role_definition by searching the list endpoint.
            # A ValueError is raised when no matching assignment is found.
            has_assignment = False
            assignment_id = None
            try:
                find_result = manager.execute(
                    operation="find",
                    module_name="role_user_assignment",
                    ansible_data={
                        "role_definition": str(role_def_id),
                        "user_id": user_id,
                    },
                )
                has_assignment = bool(find_result and find_result.get("id"))
                assignment_id = find_result.get("id") if has_assignment else None
            except ValueError:
                # No matching assignment found — has_assignment stays False.
                has_assignment = False

            if is_platform_auditor_desired and not has_assignment:
                # Grant auditor: create a role_user_assignment.
                manager.execute(
                    operation="create",
                    module_name="role_user_assignment",
                    ansible_data={
                        "role_definition": str(role_def_id),
                        "user_id": user_id,
                        "state": "present",
                    },
                )
                result["changed"] = True

            elif not is_platform_auditor_desired and has_assignment and assignment_id:
                # Revoke auditor: delete the existing role_user_assignment.
                manager.execute(
                    operation="delete",
                    module_name="role_user_assignment",
                    ansible_data={
                        "id": assignment_id,
                        "role_definition": str(role_def_id),
                        "user_id": user_id,
                        "state": "absent",
                    },
                )
                result["changed"] = True

        except Exception as exc:
            result["failed"] = True
            result["msg"] = "Failed to manage platform auditor role assignment: %s" % str(exc)

    def _handle_organization_memberships(self, result: dict, organizations: list) -> None:
        """Ensure the user has the Organization Member role in each requested organization.

        Gateway represents organization membership as an Organization Member role
        assignment. This keeps the legacy ``organizations`` input useful for import
        while using the supported role-assignment API.
        """
        if not organizations:
            return

        manager = self._client
        if manager is None:
            result["failed"] = True
            result["msg"] = "A manager is required to reconcile user organization memberships"
            return

        try:
            role_definition_id = manager.lookup_resource_id("role_definitions", "name", "Organization Member", service="gateway")
            if role_definition_id is None:
                raise ValueError("The Gateway 'Organization Member' role definition was not found")

            organization_ids = []
            seen_ids = set()
            for organization in organizations:
                organization_id = manager.lookup_resource_id("organizations", "name", str(organization), service="gateway")
                if organization_id is None:
                    raise ValueError("Organization '%s' was not found" % organization)
                organization_id = int(organization_id)
                if organization_id not in seen_ids:
                    seen_ids.add(organization_id)
                    organization_ids.append(organization_id)

            user_data = result.get("user") or {}
            user_id = result.get("id") or user_data.get("id")
            if not user_id:
                if self._task.check_mode:
                    result["changed"] = bool(organization_ids) or result.get("changed", False)
                    return
                raise ValueError("The user ID is unavailable; cannot assign organization memberships")

            for organization_id in organization_ids:
                assignment_data = {
                    "role_definition": str(role_definition_id),
                    "object_id": organization_id,
                    "user_id": user_id,
                }
                try:
                    assignment = manager.execute(
                        operation="find",
                        module_name="role_user_assignment",
                        ansible_data=assignment_data,
                    )
                    if assignment and assignment.get("id"):
                        continue
                except Exception as exc:
                    if not self._is_resource_not_found(exc):
                        raise

                if self._task.check_mode:
                    result["changed"] = True
                    continue

                manager.execute(
                    operation="create",
                    module_name="role_user_assignment",
                    ansible_data=assignment_data,
                )
                result["changed"] = True

        except Exception as exc:
            result["failed"] = True
            result["msg"] = "Failed to reconcile user organization memberships: %s" % exc

    def run(self, tmp: object = None, task_vars: dict = None) -> dict:
        """Run the user action plugin.

        Extends the base run() to handle ``is_platform_auditor`` via
        role_user_assignment CRUD rather than a direct user PATCH.
        The field is a computed, read-only value on the user object, so it
        cannot be set via PATCH — the underlying role assignment must be
        created or deleted instead (identical to the stable-2.6 behaviour).

        Args:
            tmp: Temporary path (unused, kept for API compatibility).
            task_vars: Task variables from Ansible.

        Returns:
            dict: Result dict with ``changed``, ``failed``, and user resource fields.
        """
        # Capture custom association inputs before the base CRUD flow processes args.
        # Check both canonical name and alias since self._task.args uses the key
        # the user typed, not the resolved canonical name.
        is_platform_auditor_desired = self._task.args.get("is_platform_auditor", self._task.args.get("auditor"))
        organizations = self._task.args.get("organizations")

        result = super().run(tmp, task_vars)

        if result.get("failed"):
            return result

        if self._task.args.get("state", "present") in ("absent", "deleted", "exists"):
            return result

        # Handle is_platform_auditor via role_user_assignment (stable-2.6 parity).
        if is_platform_auditor_desired is not None:
            self._handle_platform_auditor(result, bool(is_platform_auditor_desired))

        if organizations is not None:
            self._handle_organization_memberships(result, organizations)

        return result
