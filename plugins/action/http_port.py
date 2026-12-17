#!/usr/bin/env python
# -*- coding: utf-8 -*-
# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
from __future__ import absolute_import, division, print_function

__metaclass__ = type
from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.http_port import AnsibleHttpPort
from ansible_collections.ansible.platform.plugins.plugin_utils.api.gateway.v1.http_port import CLEARABLE_STRING_FIELDS


class ActionModule(BaseResourceActionPlugin):
    MODULE_NAME = "http_port"
    MODEL_CLASS = AnsibleHttpPort
    _DEFAULT_FIELDS_TO_OMIT_ON_UPDATE = frozenset({"use_https", "is_api_port"})
    _CLEARABLE_STRING_FIELDS = CLEARABLE_STRING_FIELDS

    def _should_update(self, desired_data: dict, current_data: dict) -> bool:
        """Compare the requested changes with the stored port.

        Args:
            desired_data: Validated task arguments.
            current_data: Port returned by the lookup.

        Returns:
            bool: Whether the task requests a change to the port.
        """
        desired = dict(desired_data)
        # A numeric name selects the port by ID. Only new_name can rename it.
        if str(desired.get("name", "")).strip().isdigit():
            desired.pop("name")
        return super()._should_update(desired, current_data)
