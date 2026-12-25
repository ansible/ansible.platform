#!/usr/bin/env python
# -*- coding: utf-8 -*-
# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
from __future__ import absolute_import, division, print_function

__metaclass__ = type

from typing import Any

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.service_type import AnsibleServiceType


class ActionModule(BaseResourceActionPlugin):
    MODULE_NAME = "service_type"
    MODEL_CLASS = AnsibleServiceType

    def _find_existing_resource(self, manager: Any, resource_data: dict) -> dict:
        """Find a service type and refuse a rename onto a different service type.

        A completed rename is still resolved by the base action when the original
        name is gone. When the original name is still present, a different resource
        that already uses ``new_name`` must be left unchanged.

        Args:
            manager: Client used to query the API.
            resource_data: Validated service type fields.

        Returns:
            dict: The service type selected for this task.

        Raises:
            ValueError: If ``new_name`` belongs to a different service type.
        """
        existing = super()._find_existing_resource(manager, resource_data)
        new_name = resource_data.get("new_name")
        current_name = resource_data.get(self.LOOKUP_FIELD)
        if not new_name or str(new_name) == str(current_name) or resource_data.get("state") in ("absent", "exists"):
            return existing

        renamed_data = self._rename_lookup_data(resource_data, new_name)
        try:
            rename_target = super()._find_existing_resource(manager, renamed_data)
        except Exception as exc:
            if self._is_resource_not_found(exc):
                return existing
            raise

        existing_id = existing.get("id")
        target_id = rename_target.get("id")
        if existing_id is None or target_id is None or str(existing_id) != str(target_id):
            raise ValueError("Cannot rename service type '%s': service type '%s' already exists" % (current_name, new_name))
        return existing
