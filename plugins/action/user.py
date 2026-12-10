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


class ActionModule(BaseResourceActionPlugin):
    """Action plugin for the user module."""

    MODULE_NAME = "user"
    MODEL_CLASS = AnsibleUser
    _ENFORCED_EMPTY_STRING_FIELDS = frozenset({"email", "first_name", "last_name"})
    LOOKUP_FIELD = "username"

    # These fields are removed from the resource payload. Password is excluded
    # from comparison because the API returns "$encrypted$", not plaintext.
    _WRITE_ONLY_FIELDS = frozenset({"update_secrets", "password"})
    _NO_LOG_FIELDS = frozenset({"password"})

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

        The base class default (``asdict(resource)``) would serialize every
        ``AnsibleUser`` field, including ones left at their dataclass default
        (e.g. ``is_superuser=None``), silently overwriting server-side state
        on update.  This override sends only the fields the operator actually
        specified in the task.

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
