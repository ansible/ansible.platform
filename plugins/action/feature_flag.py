#!/usr/bin/env python
# -*- coding: utf-8 -*-
# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
from __future__ import absolute_import, division, print_function

__metaclass__ = type
from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.feature_flag import AnsibleFeatureFlag
from ansible_collections.ansible.platform.plugins.plugin_utils.api.gateway.v1.feature_flag import FEATURE_FLAG_METADATA_FIELDS


class ActionModule(BaseResourceActionPlugin):
    MODULE_NAME = "feature_flag"
    MODEL_CLASS = AnsibleFeatureFlag
    _UNSUPPORTED_OPERATIONS = frozenset({"create", "delete"})

    @staticmethod
    def _format_nested_resource_output(validated_output: dict, manager_result: dict) -> dict:
        """Include Gateway feature flag metadata in the nested resource.

        Args:
            validated_output: The fields already formatted for this flag.
            manager_result: The original flag data from the manager.

        Returns:
            dict: The feature flag resource with its read-only metadata.
        """
        output = {**validated_output, **{field: manager_result[field] for field in FEATURE_FLAG_METADATA_FIELDS if field in manager_result}}
        # The manager keeps the computed value separate from the task's state directive.
        if manager_result.get("flag_state") is not None:
            output["state"] = manager_result["flag_state"]
        return output
