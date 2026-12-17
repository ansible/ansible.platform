#!/usr/bin/env python
# -*- coding: utf-8 -*-
# (c) 2026, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from __future__ import absolute_import, division, print_function

__metaclass__ = type

from typing import Any

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.job_template import AnsibleJobTemplate
from ansible_collections.ansible.platform.plugins.plugin_utils.api.controller.v2.job_template import (
    BASE_PATH,
    resolve_inventory_id,
    resolve_job_template_organization,
)

# sub-endpoint name -> (lookup_endpoint, lookup_field) used to resolve association items to IDs.
_ASSOC_MAP = {
    "credentials": ("credentials", "name"),
    "labels": ("labels", "name"),
    "instance_groups": ("instance_groups", "name"),
    "notification_templates_started": ("notification_templates", "name"),
    "notification_templates_success": ("notification_templates", "name"),
    "notification_templates_error": ("notification_templates", "name"),
}

_SERVICE = "controller"


class ActionModule(BaseResourceActionPlugin):
    MODULE_NAME = "job_template"
    MODEL_CLASS = AnsibleJobTemplate
    LOOKUP_FIELD = "name"

    # Safety net: _prepare_action() pops these from resource_data if any slip
    # through the manual pop in run() below, so MODEL_CLASS(**resource_data)
    # never chokes on them.
    _WRITE_ONLY_FIELDS = frozenset(
        {
            "copy_from",
            "survey_spec",
        }
        | set(_ASSOC_MAP)
    )

    def _find_existing_resource(self, manager: Any, resource_data: dict) -> dict:
        """Find the destination, using its ID once Controller has made the copy.

        Args:
            manager: Client used to query Controller.
            resource_data: Validated job template selectors.

        Returns:
            dict: The matching job template.

        Raises:
            ValueError: If the newly copied template cannot be read.
        """
        if self._copied_template_id is None:
            return super()._find_existing_resource(manager, resource_data)

        # A copy initially inherits the source project. Apply the requested
        # project and other overrides to that copy even if its scope differs.
        try:
            found = super()._find_existing_resource(manager, {"name": str(self._copied_template_id)})
        except Exception as exc:
            if not self._is_resource_not_found(exc):
                raise
            raise ValueError(f"Could not read copied job template ID {self._copied_template_id}") from exc
        if found.get("id") != self._copied_template_id:
            raise ValueError(f"Could not read copied job template ID {self._copied_template_id}")
        return found

    def _should_update(self, desired_data, current_data):
        """Compare user-facing FK names or IDs without treating organization as a JT field."""
        desired = dict(desired_data)
        organization = desired.pop("organization", None)
        inventory_organization = desired.pop("inventory_organization", None) or organization
        inventory = desired.get("inventory")
        current_inventory_id = current_data.get("inventory_id")
        inventory_name_matches = inventory == current_data.get("inventory")
        compare_inventory_ids = (
            inventory_organization is not None or str(inventory).isdigit() or (current_inventory_id is not None and not inventory_name_matches)
        )
        if inventory is not None and compare_inventory_ids:
            desired_inventory_id = resolve_inventory_id(self._client, inventory, inventory_organization)
            if str(desired_inventory_id) != str(current_inventory_id):
                return True
            desired.pop("inventory")

        for field, endpoint in (
            ("project", "projects"),
            ("execution_environment", "execution_environments"),
            ("webhook_credential", "credentials"),
        ):
            value = desired.get(field)
            if value is not None and str(value).isdigit() and current_data.get(field) is not None:
                resource = self._client.search_api(f"{BASE_PATH.rsplit('/', 1)[0]}/{endpoint}/{value}/")
                desired[field] = resource.get("name", value)
        return super()._should_update(desired, current_data)

    def run(self, tmp=None, task_vars=None):
        if task_vars is None:
            task_vars = {}

        copy_from = self._task.args.get("copy_from")
        survey_spec = self._task.args.get("survey_spec")
        association_data = {field: self._task.args.get(field) for field in _ASSOC_MAP}

        name = self._task.args.get("name")
        state = self._task.args.get("state", "present")
        check_mode = self._task.check_mode

        # copy_from replaces create: copy the source resource under the new name first.
        # The normal CRUD flow below then finds the newly copied resource by ID and
        # applies any remaining parameters as an update, exactly like the idempotent
        # create-or-update path does for a plain create. Mirrors the legacy
        # awx_collection job_template module's copy_from.
        # Never actually copy under check_mode — the subsequent CRUD call still runs and
        # (not finding a resource under the target name) reports a simulated create.
        copied = False
        self._copied_template_id = None
        if copy_from and state not in ("absent", "exists") and not check_mode:
            try:
                params = self._validate_action_input().validated_params
            except Exception as exc:
                return {"changed": False, "failed": True, "msg": str(exc)}
            try:
                super(BaseResourceActionPlugin, self).run(tmp, task_vars)
                self._task_vars = task_vars
                manager, facts_to_set = self._get_or_spawn_manager(task_vars)
                self._client = manager
                organization_id = resolve_job_template_organization(manager, params.get("organization"))
                destination = {"name": str(name), "organization": str(organization_id) if organization_id is not None else None, "_platform_find_by_name": True}
                try:
                    existing = self._find_existing_resource(manager, destination)
                except Exception as exc:
                    if not self._is_resource_not_found(exc):
                        raise
                    existing = {}
                if not existing.get("id"):
                    copy_result = manager.copy_resource(self.MODULE_NAME, copy_from, name, BASE_PATH, service=_SERVICE)
                    copied = True
                    self._copied_template_id = copy_result.get("id")
                    if not self._copied_template_id:
                        raise ValueError("Controller did not return an ID for the copied job template")
            except Exception as exc:
                return {"changed": copied, "failed": True, "msg": "Failed to copy from '%s': %s" % (copy_from, exc)}

        result = super().run(tmp, task_vars)
        if copied:
            result["changed"] = True
        if result.get("failed") or state in ("absent", "exists"):
            return result

        jt_id = result.get("id") or (result.get(self.MODULE_NAME) or {}).get("id")
        if not jt_id:
            return result

        try:
            manager = self._client
            changed = False
            for field, (lookup_endpoint, lookup_field) in _ASSOC_MAP.items():
                desired = association_data.get(field)
                if desired is not None and manager.manage_associations(
                    BASE_PATH, jt_id, field, desired, lookup_endpoint, lookup_field, service=_SERVICE, check_mode=check_mode
                ):
                    changed = True
            if survey_spec is not None and manager.manage_sub_resource(BASE_PATH, jt_id, "survey_spec", survey_spec, check_mode=check_mode):
                changed = True
        except Exception as exc:
            result["failed"] = True
            result["msg"] = "Failed to reconcile associations/survey_spec: %s" % exc
            return result

        if changed:
            result["changed"] = True
        return result
