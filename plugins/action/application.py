#!/usr/bin/env python
# -*- coding: utf-8 -*-
# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
from __future__ import absolute_import, division, print_function

__metaclass__ = type
from typing import Any

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.application import AnsibleApplication
from ansible_collections.ansible.platform.plugins.plugin_utils.api.gateway.v1.application import (
    CLEARABLE_STRING_FIELDS,
    resolve_application_references,
    serialize_uri_list,
)


class ActionModule(BaseResourceActionPlugin):
    MODULE_NAME = "application"
    MODEL_CLASS = AnsibleApplication
    _DEFAULT_FIELDS_TO_OMIT_ON_UPDATE = frozenset({"pkce_required"})
    _CLEARABLE_STRING_FIELDS = CLEARABLE_STRING_FIELDS

    # API-generated; returned flat only, not in the nested dict (not round-trip safe as input).
    # client_secret is only present in the POST response — absent on GET/PATCH.
    _EXTRA_RETURN_FIELDS = frozenset({"client_id", "client_secret"})

    # redirect_uris fields are stored as space-separated strings by the API; split to list on output.
    _SPACE_SEPARATED_LIST_FIELDS = frozenset({"redirect_uris", "post_logout_redirect_uris"})

    def _find_existing_resource(self, manager: Any, resource_data: dict) -> dict:
        """Find an application and omit the Gateway's masked secret placeholder.

        Args:
            manager: Client used to query the API.
            resource_data: Validated application fields used for the lookup.

        Returns:
            dict: The matching application without a masked client secret.
        """
        found = super()._find_existing_resource(manager, resource_data)
        if found.get("client_secret") == "$encrypted$":
            found.pop("client_secret")
        return found

    def _should_update(self, desired_data: dict, current_data: dict) -> bool:
        """Compare the desired application using Gateway's stored field formats.

        Args:
            desired_data: Validated application fields supplied by the task.
            current_data: Existing application returned by Gateway.

        Returns:
            bool: Whether the requested application fields differ.
        """
        comparable = desired_data.copy()
        new_organization = comparable.pop("new_organization", None)
        organization = new_organization if new_organization is not None else comparable.get("organization")
        comparable.update(resolve_application_references(organization, comparable.get("user"), self._client))
        for field in self._SPACE_SEPARATED_LIST_FIELDS & comparable.keys():
            comparable[field] = serialize_uri_list(comparable[field])
        return super()._should_update(comparable, current_data)
