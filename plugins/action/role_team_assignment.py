#!/usr/bin/env python
# -*- coding: utf-8 -*-
# (c) 2025, Ansible Platform Collection Contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
from __future__ import absolute_import, division, print_function

__metaclass__ = type

import traceback as _tb

from ansible.errors import AnsibleError
from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.role_team_assignment import AnsibleRoleTeamAssignment
from ansible_collections.ansible.platform.plugins.plugin_utils.api.gateway.v1.role_team_assignment import TeamNotFoundError, resolve_team_id
from ansible_collections.ansible.platform.plugins.plugin_utils.resource_type_map import get_expected_assignment_type

_get_expected_endpoint = get_expected_assignment_type


class ActionModule(BaseResourceActionPlugin):
    MODULE_NAME = "role_team_assignment"
    MODEL_CLASS = AnsibleRoleTeamAssignment
    LOOKUP_FIELD = "id"
    _WRITE_ONLY_FIELDS = frozenset({"assignment_objects"})
    _PRESERVE_RESULT_ID_FIELDS = frozenset({"object_id"})
    _MUTUALLY_EXCLUSIVE = [
        ["team", "team_ansible_id"],
        ["object_id", "object_ansible_id"],
        ["object_id", "assignment_objects"],
        ["object_ansible_id", "assignment_objects"],
    ]

    def _resolve_fks_to_strings(self, manager, data_dict):
        """Resolve role_definition and team names to numeric IDs; pop lookup-only fields."""
        if "role_definition" in data_dict:
            if not str(data_dict["role_definition"]).isdigit():
                try:
                    data_dict["role_definition"] = str(manager.lookup_resource_id("role_definitions", "name", data_dict["role_definition"]))
                except ValueError as _exc:
                    if not self._is_resource_not_found(_exc):
                        raise
                    self._display.warning(
                        "role_team_assignment: could not resolve role_definition %r to an ID (%s). "
                        "Pass the numeric ID directly to skip lookup." % (data_dict["role_definition"], _exc)
                    )
                    data_dict["role_definition"] = str(data_dict["role_definition"])
            else:
                data_dict["role_definition"] = str(data_dict["role_definition"])

        # organization is lookup-only for the receiving team; never send to the API
        organization = data_dict.pop("organization", None)
        if "team" in data_dict:
            try:
                data_dict["team"] = resolve_team_id(manager, data_dict["team"], organization)
            except TeamNotFoundError:
                raise  # Caller (run/_run_standard) decides based on state
            except Exception as _exc:
                raise AnsibleError("role_team_assignment: %s" % _exc) from _exc

        return data_dict

    def run(self, tmp=None, task_vars=None):
        if not self._task.args.get("assignment_objects"):
            return super().run(tmp, task_vars)

        if task_vars is None:
            task_vars = {}
        self._task_vars = task_vars
        result = super(BaseResourceActionPlugin, self).run(tmp, task_vars)
        del tmp

        try:
            validated_params = self._validate_action_input().validated_params

            manager, facts_to_set = self._get_or_spawn_manager(task_vars)
            if facts_to_set:
                result["ansible_facts"] = facts_to_set
                result["_ansible_facts_cacheable"] = True

            state = validated_params.get("state", "present")
            check_mode = getattr(self._task, "check_mode", False)
            assignment_objects_raw = validated_params.get("assignment_objects") or []

            role_def_name = validated_params.get("role_definition", "")
            _role_content_type = None
            if any(obj.get("name") and obj.get("type") for obj in assignment_objects_raw):
                _role_def_obj = manager.execute(
                    operation="find",
                    module_name="role_definition",
                    ansible_data={"name": role_def_name},
                )
                _role_content_type = (_role_def_obj or {}).get("content_type") if _role_def_obj else None

            _skip = self._AUTH_PARAMS | {"assignment_objects", "state", "object_id", "object_ansible_id"}
            base_data = {k: v for k, v in validated_params.items() if v is not None and v != "" and k not in _skip}
            try:
                base_data = self._resolve_fks_to_strings(manager, base_data)
            except TeamNotFoundError as exc:
                if state != "absent":
                    raise AnsibleError("role_team_assignment: %s" % exc) from exc
                result.update({"changed": False, "failed": False, self.MODULE_NAME: {"state": "absent"}})
                return result

            all_changed = False
            assignments = []

            _orig_role_def = validated_params.get("role_definition")
            _orig_team = validated_params.get("team")
            _orig_team_ansible_id = validated_params.get("team_ansible_id")

            def _humanise(api_result, obj_item):
                humanised = dict(api_result)
                if _orig_role_def:
                    humanised["role_definition"] = _orig_role_def
                if _orig_team:
                    humanised["team"] = _orig_team
                elif _orig_team_ansible_id:
                    humanised["team_ansible_id"] = _orig_team_ansible_id
                if obj_item and obj_item.get("name"):
                    humanised["object_name"] = obj_item["name"]
                    humanised["object_type"] = obj_item.get("type")
                return humanised

            for obj in assignment_objects_raw:
                per_obj = dict(base_data)

                if obj.get("object_id") is not None:
                    per_obj["object_id"] = str(obj["object_id"])
                elif obj.get("object_ansible_id"):
                    per_obj["object_ansible_id"] = str(obj["object_ansible_id"])
                elif obj.get("name") and obj.get("type"):
                    _expected_endpoint = _get_expected_endpoint(_role_content_type)
                    if _expected_endpoint and obj["type"] != _expected_endpoint:
                        raise AnsibleError(
                            "Role '{role}' has content_type '{ct}' which requires type '{expected}' in assignment_objects, but got '{provided}'.".format(
                                role=role_def_name,
                                ct=_role_content_type or "unknown",
                                expected=_expected_endpoint,
                                provided=obj["type"],
                            )
                        )
                    lookup_data = dict(per_obj)
                    lookup_data["object_lookup"] = {
                        "name": obj["name"],
                        "type": obj["type"],
                        "organization": obj.get("organization"),
                    }
                    try:
                        resolved = manager.execute(
                            operation="resolve",
                            module_name=self.MODULE_NAME,
                            ansible_data=lookup_data,
                        )
                        per_obj["object_id"] = str(resolved["object_id"])
                    except Exception as exc:
                        raise AnsibleError(
                            "Could not resolve %s '%s'%s: %s"
                            % (
                                obj["type"],
                                obj["name"],
                                (" (organization=%s)" % obj["organization"]) if obj.get("organization") else "",
                                exc,
                            )
                        ) from exc
                elif obj.get("name") and not obj.get("type"):
                    raise AnsibleError("Assignment Object has been defined only with name, but no type is associated with it")
                if state == "present":
                    try:
                        find_result = manager.execute(operation="find", module_name=self.MODULE_NAME, ansible_data=per_obj)
                        if find_result and find_result.get("id"):
                            assignments.append(_humanise(find_result, obj))
                            continue
                    except Exception as exc:
                        if not (self._is_resource_not_found(exc) or self._is_resource_scope_mismatch(exc)):
                            raise
                    if check_mode:
                        all_changed = True
                        assignments.append(_humanise({"id": None, **per_obj}, obj))
                        continue
                    mgr_result = manager.execute(operation="create", module_name=self.MODULE_NAME, ansible_data=per_obj)
                    all_changed = True
                    assignments.append(_humanise(mgr_result, obj))

                elif state == "absent":
                    try:
                        find_result = manager.execute(operation="find", module_name=self.MODULE_NAME, ansible_data=per_obj)
                    except Exception as exc:
                        if not (self._is_resource_not_found(exc) or self._is_resource_scope_mismatch(exc)):
                            raise
                        find_result = None
                    if find_result and find_result.get("id"):
                        if not check_mode:
                            delete_payload = dict(per_obj)
                            delete_payload["id"] = find_result["id"]
                            manager.execute(operation="delete", module_name=self.MODULE_NAME, ansible_data=delete_payload)
                        all_changed = True
                        assignments.append(_humanise(find_result, obj))

                elif state == "exists":
                    try:
                        find_result = manager.execute(operation="find", module_name=self.MODULE_NAME, ansible_data=per_obj)
                        if find_result and find_result.get("id"):
                            assignments.append(_humanise(find_result, obj))
                    except Exception as exc:
                        if not (self._is_resource_not_found(exc) or self._is_resource_scope_mismatch(exc)):
                            raise

            if state == "exists" and not assignments:
                result.update(
                    {
                        "changed": False,
                        "failed": False,
                        "exists": False,
                        self.MODULE_NAME: {},
                    }
                )
                return result

            _strip = self._ANSIBLE_DIRECTIVES | (self._READ_ONLY_FIELDS - {"id"}) | {"changed", "assignment_objects", "assignments"}
            primary = assignments[0] if assignments else {}
            clean = {k: v for k, v in primary.items() if k not in _strip}
            # A planned create in check mode has no persisted assignment to alias.
            compat_flat = self._flat_result_compat_fields(clean, "assignment_objects") if not check_mode or clean.get("id") is not None else {}

            result.update(
                {
                    "changed": all_changed,
                    "failed": False,
                    self.MODULE_NAME: clean,
                    "assignments": [{k: v for k, v in a.items() if k not in _strip} for a in assignments],
                    **compat_flat,
                }
            )
            if state == "exists":
                result["exists"] = True
                clean["exists"] = True

        except Exception as exc:
            self._display.vvv("Error in %s action plugin: %s" % (self.MODULE_NAME, exc))
            result["failed"] = True
            result["msg"] = str(exc)
            if self._display.verbosity >= 3:
                result["exception"] = _tb.format_exc()

        return result
