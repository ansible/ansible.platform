# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Unit tests for reusable BaseResourceActionPlugin preparation helpers."""

from __future__ import absolute_import, division, print_function

import unittest
from dataclasses import asdict, dataclass
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from ansible.errors import AnsibleError
from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.authenticator_user import ActionModule as AuthenticatorUserAction
from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.action.host import ActionModule as HostAction
from ansible_collections.ansible.platform.plugins.action.role_team_assignment import ActionModule as RoleTeamAssignmentAction
from ansible_collections.ansible.platform.plugins.action.role_user_assignment import ActionModule as RoleUserAssignmentAction
from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.authenticator_user import AnsibleAuthenticatorUser
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.base_transform import BaseTransformMixin
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError, get_error_response_body
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.loader import DynamicClassLoader
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.registry import APIVersionRegistry
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import TransformContext, build_endpoint_request


@dataclass
class Resource:
    name: str
    value: int = 0


class ExampleAction(BaseResourceActionPlugin):
    MODULE_NAME = "example"
    MODEL_CLASS = Resource
    _WRITE_ONLY_FIELDS = frozenset({"write_only"})
    _DEPRECATED_FIELDS = {"old_value": ("old_value is deprecated", "2.0.0")}


class OverrideResourceAction(ExampleAction):
    def _build_resource(self, resource_data):
        return Resource(name=resource_data["name"], value=resource_data.get("value", 0) + 1)


class OutputFormattingAction(ExampleAction):
    _EXTRA_RETURN_FIELDS = frozenset({"client_id"})
    _SPACE_SEPARATED_LIST_FIELDS = frozenset({"labels"})


class TestActionPreparation(unittest.TestCase):
    def _make_action(self):
        action = ExampleAction.__new__(ExampleAction)
        action._task = MagicMock()
        action._task.args = {
            "name": "resource",
            "value": 3,
            "write_only": "secret",
            "old_value": "legacy",
        }
        action._display = MagicMock()
        action._display.verbosity = 0
        return action

    def _run_present_with_find_error(self, find_error):
        action = ExampleAction.__new__(ExampleAction)
        action._task = MagicMock()
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.side_effect = [find_error, {"id": 1, "name": "resource", "value": 3, "changed": True}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"name": {}, "value": {}}},
            "validated_params": {"name": "resource", "value": 3, "state": "present"},
            "resource_data": {"name": "resource", "value": 3},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        return result, manager

    def _run_lookup_state_with_find_error(self, state, find_error):
        action = ExampleAction.__new__(ExampleAction)
        action._task = MagicMock()
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.side_effect = find_error
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"name": {}, "value": {}}},
            "validated_params": {"name": "resource", "value": 3, "state": state},
            "resource_data": {"name": "resource", "value": 3},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        return result, manager

    def test_should_update_repeated_rename_is_idempotent(self):
        """A rename to the current name does not force another update."""
        action = self._make_action()

        self.assertFalse(
            action._should_update(
                {"name": "resource", "new_name": "resource", "value": 3},
                {"name": "resource", "value": 3},
            )
        )

    def test_should_update_detects_changed_rename(self):
        """A rename to a different name still forces an update."""
        action = self._make_action()

        self.assertTrue(
            action._should_update(
                {"name": "resource", "new_name": "renamed-resource", "value": 3},
                {"name": "resource", "value": 3},
            )
        )

    def test_prepare_action_reuses_documentation_validation_and_manager(self):
        action = self._make_action()
        manager = MagicMock()
        validation = SimpleNamespace(
            validated_parameters=dict(action._task.args),
        )

        with patch.object(ActionBase, "run", return_value={"initial": True}) as base_run:
            with patch.object(action, "_get_documentation", return_value="module: example") as get_doc:
                with patch.object(action, "_build_argspec_from_docs", return_value={"argument_spec": {}}) as build_argspec:
                    with patch.object(action, "_validate_data", return_value=validation) as validate:
                        with patch.object(action, "_get_or_spawn_manager", return_value=(manager, {"platform": "fact"})) as get_manager:
                            prepared = action._prepare_action(task_vars={"inventory_hostname": "localhost"})

        base_run.assert_called_once()
        get_doc.assert_called_once_with()
        build_argspec.assert_called_once_with("module: example")
        validate.assert_called_once_with(action._task.args.copy(), {"argument_spec": {}}, "input")
        get_manager.assert_called_once_with({"inventory_hostname": "localhost"})
        self.assertIs(prepared["manager"], manager)
        self.assertEqual(prepared["resource_data"], {"name": "resource", "value": 3})
        self.assertEqual(prepared["write_only_data"], {"write_only": "secret"})
        self.assertEqual(prepared["result"]["ansible_facts"], {"platform": "fact"})
        self.assertEqual(prepared["result"]["deprecations"][0]["version"], "2.0.0")

    def test_format_resource_output_uses_validated_parameters_and_preserves_flat_extras(self):
        action = OutputFormattingAction.__new__(OutputFormattingAction)
        argspec = {"argument_spec": {"name": {}, "labels": {}}}
        manager_result = {
            "id": 7,
            "name": "raw-name",
            "labels": "raw labels",
            "client_id": "client-123",
            "unexpected": "discarded",
        }
        validation_result = SimpleNamespace(validated_parameters={"name": "normalized-name", "labels": "one two"})

        with patch.object(action, "_validate_data", return_value=validation_result):
            resource_output, flat_extras = action._format_resource_output(manager_result, argspec)

        self.assertEqual(resource_output, {"id": 7, "name": "normalized-name", "labels": ["one", "two"]})
        self.assertEqual(flat_extras, {"client_id": "client-123"})

    def test_format_resource_output_excludes_fields_even_when_declared_as_flat_extras(self):
        action = OutputFormattingAction.__new__(OutputFormattingAction)
        action._EXCLUDED_RESULT_FIELDS = frozenset({"client_id"})
        argspec = {"argument_spec": {"name": {"type": "str"}, "client_id": {"type": "str"}}}
        manager_result = {"id": 7, "name": "resource", "client_id": "synthetic-client-id"}

        resource_output, flat_extras = action._format_resource_output(manager_result, argspec)

        self.assertEqual(resource_output, {"id": 7, "name": "resource"})
        self.assertEqual(flat_extras, {})
        self.assertEqual(manager_result["client_id"], "synthetic-client-id")

    def test_flat_result_compat_fields_do_not_restore_excluded_flat_extras(self):
        action = OutputFormattingAction.__new__(OutputFormattingAction)
        action.MODULE_NAME = "application"
        action._task = MagicMock(args={})
        action._EXCLUDED_RESULT_FIELDS = frozenset({"client_id"})

        fields = action._flat_result_compat_fields({"id": 7, "name": "resource", "client_id": "synthetic-client-id"}, "create")

        self.assertEqual(fields, {"id": 7, "name": "resource"})

    def test_format_resource_output_fallback_keeps_argspec_filter_and_conversions(self):
        action = OutputFormattingAction.__new__(OutputFormattingAction)
        argspec = {"argument_spec": {"name": {}, "labels": {}}}
        manager_result = {
            "id": 7,
            "name": "raw-name",
            "labels": "one two",
            "client_id": "client-123",
            "unexpected": "discarded",
            "changed": True,
        }

        with patch.object(action, "_validate_data", side_effect=ValueError("output validation failed")):
            resource_output, flat_extras = action._format_resource_output(manager_result, argspec)

        self.assertEqual(resource_output, {"id": 7, "name": "raw-name", "labels": ["one", "two"]})
        self.assertEqual(flat_extras, {"client_id": "client-123"})

    def test_unchanged_host_result_preserves_instance_id(self):
        action = HostAction.__new__(HostAction)
        action._task = MagicMock()
        action._display = MagicMock()
        manager = MagicMock()
        manager.execute.return_value = {"id": 7, "name": "host-a", "inventory": 3, "instance_id": "i-abc123"}
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"name": {"type": "str"}, "inventory": {"type": "str"}, "instance_id": {"type": "str"}}},
            "validated_params": {"name": "host-a", "inventory": "3", "state": "present"},
            "resource_data": {"name": "host-a", "inventory": "3"},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            with patch.object(action, "_should_update", return_value=False):
                result = action.run(task_vars={})

        self.assertFalse(result["changed"])
        self.assertEqual(result["id"], 7)
        self.assertNotIn("instance_id", result)
        self.assertEqual(result["host"]["instance_id"], "i-abc123")

    def test_check_mode_delete_keeps_id_in_nested_resource_only(self):
        """A planned delete keeps the found ID nested, matching the earlier output."""
        action = ExampleAction.__new__(ExampleAction)
        action._task = MagicMock(args={"name": "resource", "state": "absent"}, check_mode=True)
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.return_value = {"id": 42, "name": "resource", "value": 3}
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"name": {}, "value": {}}},
            "validated_params": {"name": "resource", "value": 3, "state": "absent"},
            "resource_data": {"name": "resource", "value": 3},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        expected_result = {
            "changed": True,
            "failed": False,
            "example": {"state": "absent", "id": 42},
        }
        self.assertEqual(result, expected_result)
        self.assertEqual([call.kwargs["operation"] for call in manager.execute.call_args_list], ["find"])

    def test_check_mode_update_flat_id_follows_earlier_module_contract(self):
        for module_name, service, expect_flat_id in (
            ("organization", "gateway", True),
            ("controller_credential_type", "controller", True),
            ("instance", "controller", True),
            ("authenticator_user", "gateway", False),
            ("role_team_assignment", "gateway", False),
            ("role_user_assignment", "gateway", False),
            ("decision_environment", "eda", False),
        ):
            with self.subTest(module=module_name):
                action = ExampleAction.__new__(ExampleAction)
                action.MODULE_NAME = module_name
                action._task = MagicMock(args={"name": "resource", "value": 4, "state": "present"}, check_mode=True)
                action._display = MagicMock()
                action._display.verbosity = 0
                manager = MagicMock()
                manager.execute.return_value = {"id": 42, "name": "resource", "value": 1}
                prepared = {
                    "result": {},
                    "argspec": {"argument_spec": {"name": {}, "value": {}}},
                    "validated_params": {"name": "resource", "value": 4, "state": "present"},
                    "resource_data": {"name": "resource", "value": 4},
                    "write_only_data": {},
                    "manager": manager,
                }

                with patch.object(action, "_prepare_action", return_value=prepared):
                    with patch.object(action, "_format_resource_output", return_value=({"id": 42, "name": "resource", "value": 1}, {})):
                        with patch("ansible_collections.ansible.platform.plugins.action.base_action._api_version_registry") as registry:
                            registry.return_value.get_service_for_module.return_value = service
                            result = action.run(task_vars={})

                expected_flat_id = {"id": 42} if expect_flat_id else {}
                expected_result = {
                    **expected_flat_id,
                    "changed": True,
                    "failed": False,
                    module_name: {"name": "resource", "id": 42},
                }
                self.assertEqual(result, expected_result)
                manager.execute.assert_called_once()
                self.assertEqual(manager.execute.call_args.kwargs["operation"], "find")
                self.assertEqual(manager.execute.call_args.kwargs["module_name"], module_name)

    def test_exists_returns_only_historically_flat_id_and_nested_resource(self):
        """An exists lookup keeps its historical flat ID and nested resource."""
        action = ExampleAction.__new__(ExampleAction)
        action.MODULE_NAME = "controller_credential_type"
        action._task = MagicMock(args={"name": "resource", "state": "exists"}, check_mode=False)
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        find_result = {"id": 42, "name": "resource", "value": 3}
        manager.execute.return_value = find_result
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"name": {}, "value": {}}},
            "validated_params": {"name": "resource", "value": 3, "state": "exists"},
            "resource_data": {"name": "resource", "value": 3},
            "write_only_data": {},
            "manager": manager,
        }
        formatted_fields = {"id": 42, "name": "resource", "value": 3}

        with patch.object(action, "_prepare_action", return_value=prepared):
            with patch.object(action, "_format_resource_output", return_value=(formatted_fields, {})):
                with patch.object(APIVersionRegistry, "get_service_for_module", return_value="controller"):
                    result = action.run(task_vars={})

        expected_result = {
            "id": 42,
            "changed": False,
            "failed": False,
            "exists": True,
            "controller_credential_type": formatted_fields,
        }
        self.assertEqual(result, expected_result)

    def test_exists_flat_id_is_limited_to_historical_module_contracts(self):
        """Only modules that historically supported exists keep a flat ID."""
        action = ExampleAction.__new__(ExampleAction)
        action._task = MagicMock(args={})
        result_data = {"id": 42, "name": "resource"}

        for service, module_name, expected in (
            ("gateway", "organization", {"id": 42}),
            ("controller", "controller_credential_type", {"id": 42}),
            ("eda", "eda_credential_input_source", {"id": 42}),
            ("gateway", "feature_flag", {}),
            ("gateway", "role_user_assignment", {}),
            ("gateway", "role_team_assignment", {}),
            ("controller", "job_launch", {}),
            ("controller", "instance", {}),
            ("eda", "eda_project", {}),
        ):
            with self.subTest(service=service, module=module_name):
                action.MODULE_NAME = module_name
                with patch.object(APIVersionRegistry, "get_service_for_module", return_value=service):
                    self.assertEqual(action._flat_result_compat_fields(result_data, "find"), expected)

    def test_flat_result_compat_fields_follow_source_module_and_operation(self):
        """Only fields returned by the earlier module stay flat on each path."""
        action = ExampleAction.__new__(ExampleAction)
        action._task = MagicMock(args={})
        result_data = {"id": 42, "name": "resource", "email": "a@example.com"}

        action.MODULE_NAME = "controller_credential_type"
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="controller"):
            self.assertEqual(action._flat_result_compat_fields(result_data, "create"), {"id": 42, "name": "resource"})
            self.assertEqual(action._flat_result_compat_fields(result_data, "update"), {"id": 42})
            self.assertEqual(action._flat_result_compat_fields(result_data, "unchanged"), {"id": 42})

        action.MODULE_NAME = "instance"
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="controller"):
            self.assertEqual(action._flat_result_compat_fields(result_data, "create"), {"id": 42, "name": "resource"})
            self.assertEqual(action._flat_result_compat_fields(result_data, "find"), {})

        action.MODULE_NAME = "user"
        controller_user_result = {"id": 42, "username": "alice", "email": "a@example.com"}
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="gateway"):
            self.assertEqual(
                action._flat_result_compat_fields(controller_user_result, "create"),
                {"id": 42, "name": "alice", "username": "alice"},
            )
            self.assertEqual(action._flat_result_compat_fields(result_data, "unchanged"), {})

        action.MODULE_NAME = "eda_credential"
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="eda"):
            self.assertEqual(action._flat_result_compat_fields(controller_user_result, "create"), {"id": 42})

        action.MODULE_NAME = "service_key"
        action._EXTRA_RETURN_FIELDS = frozenset({"secret"})
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="gateway"):
            self.assertEqual(
                action._flat_result_compat_fields({"id": 9, "secret": "$encrypted$"}, "update"),
                {"id": 9, "secret": "$encrypted$"},
            )

        action.MODULE_NAME = "role_team_assignment"
        assignment_result = {"id": 52, "summary_fields": {"team": {"id": 7}}}
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="gateway"):
            self.assertEqual(
                action._flat_result_compat_fields(assignment_result, "create"),
                {"id": 52, "summary_fields": assignment_result["summary_fields"]},
            )
            self.assertEqual(action._flat_result_compat_fields(assignment_result, "unchanged"), {})

        action.MODULE_NAME = "role_user_assignment"
        assignment_result = {"id": 52, "summary_fields": {"user": {"id": 7}}, "object_id": 202}
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="gateway"):
            self.assertEqual(
                action._flat_result_compat_fields(assignment_result, "create"),
                {"id": 52, "summary_fields": assignment_result["summary_fields"]},
            )
            self.assertEqual(action._flat_result_compat_fields(assignment_result, "update"), {})

        action.MODULE_NAME = "authenticator_user"
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="gateway"):
            self.assertEqual(
                action._flat_result_compat_fields(assignment_result, "create"),
                {"id": 52, "summary_fields": assignment_result["summary_fields"]},
            )
            self.assertEqual(action._flat_result_compat_fields(assignment_result, "update"), {})

        action.MODULE_NAME = "eda_credential"
        action._task.args = {"copy_from": "source-credential", "state": "present"}
        with patch.object(APIVersionRegistry, "get_service_for_module", return_value="eda"):
            self.assertEqual(action._flat_result_compat_fields(result_data, "create"), {})
            self.assertEqual(action._flat_result_compat_fields(result_data, "update"), {})

    def test_run_dispatches_to_build_resource_override(self):
        action = OverrideResourceAction.__new__(OverrideResourceAction)
        action.MODULE_NAME = "controller_credential_type"
        action._task = MagicMock()
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.return_value = {"id": 1, "name": "resource", "value": 5, "changed": True}
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"name": {}, "value": {}}},
            "validated_params": {"name": "resource", "value": 4, "state": "present"},
            "resource_data": {"name": "resource", "value": 4},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            with patch.object(action, "_resolve_lookup"):
                with patch.object(action, "_build_resource", wraps=action._build_resource) as build_resource:
                    with patch.object(APIVersionRegistry, "get_service_for_module", return_value="controller"):
                        result = action.run(task_vars={})

        build_resource.assert_called_once_with({"name": "resource", "value": 4})
        self.assertEqual(result["id"], 1)

    def test_run_creates_resource_after_empty_list_lookup(self):
        """A successful list lookup with no results remains a valid create case."""
        with self.assertRaisesRegex(ValueError, "Resource with name=resource not found") as lookup_error:
            BaseTransformMixin.select_find_result({"count": 0, "results": []}, "name", "resource")
        result, manager = self._run_present_with_find_error(lookup_error.exception)

        self.assertFalse(result["failed"])
        self.assertTrue(result["changed"])
        self.assertEqual(manager.execute.call_count, 2)
        self.assertEqual(manager.execute.call_args_list[0].kwargs["operation"], "find")
        self.assertEqual(manager.execute.call_args_list[1].kwargs["operation"], "create")

    def test_qualified_resource_not_found_is_false_for_lookup_states(self):
        error = ValueError("Resource 'credential-types' with name=unknown not found")

        self.assertTrue(BaseResourceActionPlugin._is_resource_not_found(error))
        for state in ("find", "exists", "gathered"):
            with self.subTest(state=state):
                result, manager = self._run_lookup_state_with_find_error(state, error)

                self.assertFalse(result["failed"])
                self.assertFalse(result["exists"])
                manager.execute.assert_called_once()

    def test_routing_404_is_not_treated_as_resource_absence(self):
        html_404 = type(
            "APIError",
            (Exception,),
            {
                "status_code": 404,
                "details": {
                    "status_code": 404,
                    "response_body": (
                        '<!doctype html><html lang="en"><head><title>Not Found</title></head>'
                        "<body><h1>Not Found</h1><p>The requested resource was not found on this server.</p></body></html>"
                    ),
                },
                "response": None,
            },
        )()
        self.assertFalse(BaseResourceActionPlugin._is_resource_not_found(html_404))
        result, manager = self._run_present_with_find_error(html_404)
        self.assertTrue(result["failed"])
        manager.execute.assert_called_once_with(operation="find", module_name="example", ansible_data={"name": "resource", "value": 3})

    def test_gateway_missing_user_json_404_allows_create(self):
        response_bodies = (
            '{"detail":"No User matches the given query."}',
            {"detail": "No User matches the given query."},
        )
        for response_body in response_bodies:
            with self.subTest(response_body_type=type(response_body).__name__):
                json_404 = type(
                    "APIError",
                    (Exception,),
                    {"status_code": 404, "details": {"status_code": 404, "response_body": response_body}, "response": None},
                )()
                self.assertTrue(BaseResourceActionPlugin._is_resource_not_found(json_404))
                result, manager = self._run_present_with_find_error(json_404)
                self.assertFalse(result["failed"])
                self.assertTrue(result["changed"])
                self.assertEqual(manager.execute.call_count, 2)
                self.assertEqual(manager.execute.call_args_list[0].kwargs["operation"], "find")
                self.assertEqual(manager.execute.call_args_list[1].kwargs["operation"], "create")

    def test_ambiguous_404_responses_do_not_attempt_create(self):
        response_bodies = (None, {"error": "Route not found"}, {"detail": "Not found."})
        for response_body in response_bodies:
            with self.subTest(response_body=response_body):
                details = {"status_code": 404}
                if response_body is not None:
                    details["response_body"] = response_body
                api_error = type(
                    "APIError",
                    (Exception,),
                    {"status_code": 404, "details": details, "response": None},
                )()

                self.assertFalse(BaseResourceActionPlugin._is_resource_not_found(api_error))
                result, manager = self._run_present_with_find_error(api_error)
                self.assertTrue(result["failed"])
                manager.execute.assert_called_once_with(operation="find", module_name="example", ansible_data={"name": "resource", "value": 3})

    def test_non_404_http_error_is_not_resource_absence(self):
        server_error = type(
            "APIError",
            (Exception,),
            {
                "status_code": 500,
                "details": {"status_code": 500, "response_body": '{"detail":"No User matches the given query."}'},
                "response": None,
            },
        )()

        self.assertFalse(BaseResourceActionPlugin._is_resource_not_found(server_error))

    def test_long_json_response_body_is_classified_using_complete_body(self):
        body = '{"detail": "No ' + ("User" + "x" * 1000) + ' matches the given query."}'
        error = type(
            "APIError",
            (),
            {
                "status_code": 404,
                "details": {"status_code": 404, "response_body": body[:500]},
                "response_body": body,
                "response": None,
            },
        )()
        self.assertTrue(BaseResourceActionPlugin._is_resource_not_found(error))

    def test_byte_response_body_is_decoded_before_json_classification(self):
        body = b'{"detail": "Not found."}\xff'
        error = type(
            "APIError",
            (),
            {
                "status_code": 404,
                "details": {"status_code": 404},
                "response_body": body,
                "response": None,
            },
        )()
        self.assertEqual(get_error_response_body(error), '{"detail": "Not found."}�')

    def test_run_does_not_create_after_lookup_error(self):
        result, manager = self._run_present_with_find_error(ValueError("503 Service Unavailable"))

        self.assertTrue(result["failed"])
        self.assertIn("503 Service Unavailable", result["msg"])
        manager.execute.assert_called_once_with(operation="find", module_name="example", ansible_data={"name": "resource", "value": 3})

    def test_role_team_assignment_keeps_scalar_object_id_nested(self):
        action = RoleTeamAssignmentAction.__new__(RoleTeamAssignmentAction)
        action._task = MagicMock()
        action._task.args = {}
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager_result = {"id": 1, "role_definition": "5", "team": "7", "object_id": 202, "changed": True}
        manager.execute.side_effect = [{}, manager_result]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"role_definition": {}, "team": {}, "object_id": {}}},
            "validated_params": {"role_definition": "5", "team": "7", "object_id": 202, "state": "present"},
            "resource_data": {"role_definition": "5", "team": "7", "object_id": 202},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            with patch.object(action, "_validate_data", return_value=SimpleNamespace(validated_parameters=manager_result)):
                result = action.run(task_vars={})

        self.assertEqual(result["role_team_assignment"]["object_id"], 202)
        self.assertNotIn("object_id", result)

    def test_role_user_assignment_preserves_resolved_object_id_in_nested_result(self):
        """Keep the resolved object_id nested even when selected by object_ansible_id."""
        action = RoleUserAssignmentAction.__new__(RoleUserAssignmentAction)
        action._task = MagicMock()
        action._task.args = {}
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager_result = {"id": 1, "role_definition": "5", "user": "alice", "object_id": 202, "changed": True}
        manager.execute.side_effect = [{}, manager_result]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"role_definition": {}, "user": {}, "object_ansible_id": {}}},
            "validated_params": {"role_definition": "5", "user": "alice", "object_ansible_id": "c891b9f7", "state": "present"},
            "resource_data": {"role_definition": "5", "user": "alice", "object_ansible_id": "c891b9f7"},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            with patch.object(action, "_validate_data", return_value=SimpleNamespace(validated_parameters=manager_result)):
                result = action.run(task_vars={})

        self.assertEqual(result["role_user_assignment"]["object_id"], 202)
        self.assertNotIn("object_id", result)

    def test_role_user_assignment_multi_create_uses_only_compat_flat_fields(self):
        action = RoleUserAssignmentAction.__new__(RoleUserAssignmentAction)
        action._task = MagicMock()
        action._task.args = {"role_definition": "5", "user": "alice", "object_ids": [202], "state": "present"}
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.side_effect = [
            ValueError("Resource with id=202 not found"),
            {
                "id": 52,
                "role_definition": "5",
                "user": "alice",
                "object_id": 202,
                "summary_fields": {"user": {"id": 7}},
                "changed": True,
            },
        ]
        params = {"role_definition": "5", "user": "alice", "object_ids": [202], "state": "present"}

        with patch.object(ActionBase, "run", return_value={}):
            with patch.object(action, "_validate_action_input", return_value=SimpleNamespace(validated_params=params)):
                with patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
                    with patch.object(APIVersionRegistry, "get_service_for_module", return_value="gateway"):
                        result = action.run(task_vars={})

        expected_assignment = {
            "id": 52,
            "role_definition": "5",
            "user": "alice",
            "object_id": 202,
            "summary_fields": {"user": {"id": 7}},
        }
        expected_result = {
            "changed": True,
            "failed": False,
            "role_user_assignment": expected_assignment,
            "id": 52,
            "summary_fields": {"user": {"id": 7}},
        }
        self.assertEqual(result, expected_result)

    def test_role_user_assignment_multi_existing_has_no_flat_id(self):
        action = RoleUserAssignmentAction.__new__(RoleUserAssignmentAction)
        action._task = MagicMock()
        action._task.args = {"role_definition": "5", "user": "alice", "object_ids": [202], "state": "present"}
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.return_value = {"id": 52, "role_definition": "5", "user": "alice", "object_id": 202}
        params = {"role_definition": "5", "user": "alice", "object_ids": [202], "state": "present"}

        with patch.object(ActionBase, "run", return_value={}):
            with patch.object(action, "_validate_action_input", return_value=SimpleNamespace(validated_params=params)):
                with patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
                    with patch.object(APIVersionRegistry, "get_service_for_module", return_value="gateway"):
                        result = action.run(task_vars={})

        expected_result = {
            "changed": False,
            "failed": False,
            "role_user_assignment": {
                "id": 52,
                "role_definition": "5",
                "user": "alice",
                "object_id": 202,
            },
        }
        self.assertEqual(result, expected_result)
        manager.execute.assert_called_once_with(
            operation="find",
            module_name="role_user_assignment",
            ansible_data={"role_definition": "5", "user": "alice", "object_id": 202},
        )

    def test_prepare_action_rejects_missing_documentation(self):
        action = self._make_action()

        with patch.object(ActionBase, "run", return_value={}):
            with patch.object(action, "_get_documentation", return_value=""):
                with self.assertRaisesRegex(Exception, "Could not load DOCUMENTATION"):
                    action._prepare_action()

    def test_run_preserves_preparation_error(self):
        action = self._make_action()

        with patch.object(action, "_prepare_action", side_effect=ValueError("invalid documentation")):
            result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "invalid documentation")


class TestExtractLaunchMetadata(unittest.TestCase):
    """Tests for _extract_launch_metadata helper."""

    def test_extracts_user_name_and_job_template_name(self):
        job_data = {
            "id": 42,
            "summary_fields": {
                "created_by": {"id": 1, "username": "admin"},
                "job_template": {"id": 10, "name": "Deploy App"},
            },
        }
        result = BaseResourceActionPlugin._extract_launch_metadata(job_data)
        assert result == {"user_name": "admin", "job_template_name": "Deploy App"}

    def test_extracts_workflow_job_template_name(self):
        job_data = {
            "summary_fields": {
                "created_by": {"id": 1, "username": "operator"},
                "workflow_job_template": {"id": 5, "name": "Release Pipeline"},
            },
        }
        result = BaseResourceActionPlugin._extract_launch_metadata(job_data)
        assert result == {"user_name": "operator", "job_template_name": "Release Pipeline"}

    def test_job_template_wins_over_workflow_job_template(self):
        job_data = {
            "summary_fields": {
                "job_template": {"id": 1, "name": "JT"},
                "workflow_job_template": {"id": 2, "name": "WJT"},
            },
        }
        result = BaseResourceActionPlugin._extract_launch_metadata(job_data)
        assert result["job_template_name"] == "JT"

    def test_returns_only_user_name_when_no_template(self):
        job_data = {
            "summary_fields": {
                "created_by": {"id": 1, "username": "sync-user"},
                "inventory_source": {"id": 3, "name": "AWS"},
            },
        }
        result = BaseResourceActionPlugin._extract_launch_metadata(job_data)
        assert result == {"user_name": "sync-user"}

    def test_returns_empty_dict_for_missing_summary_fields(self):
        assert BaseResourceActionPlugin._extract_launch_metadata({"id": 1}) == {}

    def test_returns_empty_dict_for_non_dict(self):
        assert BaseResourceActionPlugin._extract_launch_metadata(None) == {}
        assert BaseResourceActionPlugin._extract_launch_metadata("bad") == {}

    def test_handles_empty_created_by(self):
        job_data = {"summary_fields": {"created_by": {}, "job_template": {"id": 1, "name": "T"}}}
        result = BaseResourceActionPlugin._extract_launch_metadata(job_data)
        assert result == {"job_template_name": "T"}
        assert "user_name" not in result


class TestCurrentJobMetadata(unittest.TestCase):
    """Tests for current Controller task-variable metadata."""

    def test_prefers_tower_variables_over_deprecated_awx_variables(self):
        result = BaseResourceActionPlugin._current_job_metadata(
            {
                "tower_job_id": 7,
                "tower_job_template_name": "Tower template",
                "tower_user_name": "tower-user",
                "awx_job_id": 8,
                "awx_job_template_name": "AWX template",
                "awx_user_name": "awx-user",
            }
        )

        assert result == {
            "job_id": 7,
            "job_template_name": "Tower template",
            "user_name": "tower-user",
        }

    def test_preserves_existing_metadata_key_values(self):
        result = BaseResourceActionPlugin._inject_current_job_metadata(
            {
                "job_id": "caller-job",
                "controller_job_metadata": {"job_id": "custom-job", "custom": True},
            },
            {
                "tower_job_id": 7,
                "tower_job_template_name": "Tower template",
                "tower_user_name": "tower-user",
            },
        )

        assert result == {
            "job_id": "caller-job",
            "controller_job_metadata": {
                "job_id": "custom-job",
                "job_template_name": "Tower template",
                "user_name": "tower-user",
                "custom": True,
            },
        }

    def test_preserves_non_dict_metadata_key(self):
        extra_vars = {"controller_job_metadata": "caller-value"}

        result = BaseResourceActionPlugin._inject_current_job_metadata(
            extra_vars,
            {"tower_job_id": 7},
        )

        assert result == extra_vars

    def test_falls_back_to_awx_variables(self):
        result = BaseResourceActionPlugin._current_job_metadata(
            {
                "awx_job_id": 8,
                "awx_job_template_name": "AWX template",
                "awx_user_name": "awx-user",
            }
        )

        assert result == {
            "job_id": 8,
            "job_template_name": "AWX template",
            "user_name": "awx-user",
        }


class TestRoleTeamAssignmentMultiObject(unittest.TestCase):
    def _action(self, assignment_objects, manager):
        action = RoleTeamAssignmentAction.__new__(RoleTeamAssignmentAction)
        action._task = MagicMock()
        action._task.args = {"assignment_objects": assignment_objects}
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        prepared = {
            "result": {},
            "validated_params": {
                "role_definition": "404",
                "team": "7",
                "state": "absent",
                "assignment_objects": assignment_objects,
            },
            "manager": manager,
        }
        return action, prepared

    def test_deleted_numeric_role_does_not_block_object_id_cleanup(self):
        assignment_objects = [{"object_id": 202}]
        action, prepared = self._action(assignment_objects, MagicMock())

        def execute(**kwargs):
            if kwargs["operation"] == "find":
                return {"id": 11, "object_id": "202"}
            return {}

        prepared["manager"].execute.side_effect = execute
        with patch.object(ActionBase, "run", return_value={}):
            with patch.object(action, "_validate_action_input", return_value=SimpleNamespace(validated_params=prepared["validated_params"])):
                with patch.object(action, "_get_or_spawn_manager", return_value=(prepared["manager"], None)):
                    result = action.run(task_vars={})

        self.assertFalse(result["failed"])
        self.assertTrue(result["changed"])
        self.assertEqual(
            [call.kwargs["module_name"] for call in prepared["manager"].execute.call_args_list],
            ["role_team_assignment", "role_team_assignment"],
        )

    def test_name_type_selector_preserves_role_lookup_errors(self):
        assignment_objects = [{"name": "target", "type": "organizations"}]
        action, prepared = self._action(assignment_objects, MagicMock())
        prepared["manager"].execute.side_effect = ValueError("503 Service Unavailable")

        with patch.object(ActionBase, "run", return_value={}):
            with patch.object(action, "_validate_action_input", return_value=SimpleNamespace(validated_params=prepared["validated_params"])):
                with patch.object(action, "_get_or_spawn_manager", return_value=(prepared["manager"], None)):
                    result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertIn("503 Service Unavailable", result["msg"])
        prepared["manager"].execute.assert_called_once_with(
            operation="find",
            module_name="role_definition",
            ansible_data={"name": "404"},
        )

    def test_name_type_selector_keeps_content_type_validation(self):
        assignment_objects = [{"name": "target", "type": "teams"}]
        action, prepared = self._action(assignment_objects, MagicMock())
        prepared["manager"].execute.return_value = {"content_type": "shared.organization"}

        with patch.object(ActionBase, "run", return_value={}):
            with patch.object(action, "_validate_action_input", return_value=SimpleNamespace(validated_params=prepared["validated_params"])):
                with patch.object(action, "_get_or_spawn_manager", return_value=(prepared["manager"], None)):
                    result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertIn("requires type 'organizations'", result["msg"])
        prepared["manager"].execute.assert_called_once_with(
            operation="find",
            module_name="role_definition",
            ansible_data={"name": "404"},
        )


class TestRoleUserAssignmentExistsMiss(unittest.TestCase):
    def test_scalar_and_list_selector_misses_share_successful_result(self):
        selectors = (
            {"object_ansible_id": "object-uuid"},
            {"object_ids": [202]},
        )
        expected = {
            "changed": False,
            "failed": False,
            "exists": False,
            "role_user_assignment": {},
        }

        for selector in selectors:
            with self.subTest(selector=selector):
                action = RoleUserAssignmentAction.__new__(RoleUserAssignmentAction)
                action._task = MagicMock()
                action._task.args = dict(selector, state="exists")
                action._display = MagicMock()
                action._display.verbosity = 0
                manager = MagicMock()
                manager.execute.return_value = {}
                validated_params = dict(selector, role_definition="5", user="alice", state="exists")

                with patch.object(ActionBase, "run", return_value={}):
                    with patch.object(action, "_validate_action_input", return_value=SimpleNamespace(validated_params=validated_params)):
                        with patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
                            result = action.run(task_vars={})

                self.assertEqual(result, expected)


class TestRoleTeamAssignmentExists(unittest.TestCase):
    def _run_exists(self, find_result):
        action = RoleTeamAssignmentAction.__new__(RoleTeamAssignmentAction)
        action._task = MagicMock()
        action._task.args = {
            "role_definition": "5",
            "team": "7",
            "assignment_objects": [{"object_id": 202}],
            "state": "exists",
        }
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.return_value = find_result
        validated_params = {
            "role_definition": "5",
            "team": "7",
            "assignment_objects": [{"object_id": 202}],
            "state": "exists",
        }

        with patch.object(ActionBase, "run", return_value={}):
            with patch.object(action, "_validate_action_input", return_value=SimpleNamespace(validated_params=validated_params)):
                with patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
                    result = action.run(task_vars={})

        return result, manager

    def test_hit_reports_exists_without_change(self):
        result, manager = self._run_exists({"id": 11, "role_definition": "5", "team": "7", "object_id": "202"})

        self.assertFalse(result["failed"])
        self.assertFalse(result["changed"])
        self.assertTrue(result["exists"])
        self.assertEqual(result["role_team_assignment"]["id"], 11)
        self.assertEqual(result["role_team_assignment"]["object_id"], "202")
        manager.execute.assert_called_once_with(
            operation="find",
            module_name="role_team_assignment",
            ansible_data={"role_definition": "5", "team": "7", "object_id": "202"},
        )

    def test_miss_reports_not_exists_without_failure(self):
        result, manager = self._run_exists({})

        self.assertFalse(result["failed"])
        self.assertFalse(result["changed"])
        self.assertFalse(result["exists"])
        self.assertEqual(result["role_team_assignment"], {})
        manager.execute.assert_called_once_with(
            operation="find",
            module_name="role_team_assignment",
            ansible_data={"role_definition": "5", "team": "7", "object_id": "202"},
        )


@pytest.mark.parametrize(
    ("action_class", "selector"),
    [
        pytest.param(RoleUserAssignmentAction, {"user_id": 7, "object_ids": ["202"]}, id="user"),
        pytest.param(RoleTeamAssignmentAction, {"team": "7", "assignment_objects": [{"object_id": 202}]}, id="team"),
    ],
)
def test_role_assignment_exists_surfaces_routing_404(action_class, selector):
    action = action_class.__new__(action_class)
    action._task = MagicMock(args={"role_definition": "5", "state": "exists", **selector}, check_mode=False)
    action._display = MagicMock(verbosity=0)
    manager = MagicMock()
    routing_error = APIError(
        "API request failed: HTTP 404",
        status_code=404,
        response_body='{"error": "Route not found"}',
    )
    manager.execute.side_effect = routing_error

    with (
        patch.object(ActionBase, "run", return_value={}),
        patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)),
    ):
        result = action.run(task_vars={})

    assert result == {"failed": True, "msg": str(routing_error)}
    manager.execute.assert_called_once()
    assert manager.execute.call_args.kwargs["operation"] == "find"


class TestAuthenticatorUserLookup(unittest.TestCase):
    """Tests for authenticator-user lookup resolution."""

    def _run_exists_check(self, base_result, authenticator_user_id="42", authenticator="7"):
        action = AuthenticatorUserAction.__new__(AuthenticatorUserAction)
        action._task = MagicMock()
        action._task.args = {
            "authenticator_user_id": authenticator_user_id,
            "authenticator": authenticator,
            "state": "exists",
        }
        action._client = MagicMock()
        with patch.object(BaseResourceActionPlugin, "run", return_value=base_result):
            result = action.run(task_vars={})
        return result, action._client

    def test_exists_fails_when_authenticator_user_is_missing(self):
        result, _manager = self._run_exists_check({"changed": False, "exists": False})

        self.assertTrue(result["failed"])
        self.assertFalse(result["exists"])
        self.assertFalse(result["changed"])

    def test_exists_fails_when_authenticator_does_not_match(self):
        action = AuthenticatorUserAction.__new__(AuthenticatorUserAction)
        action._task = MagicMock()
        action._task.args = {"authenticator_user_id": "42", "authenticator": "Destination", "state": "exists"}
        action._client = MagicMock()
        action._client.lookup_resource_id.side_effect = [12, 9]
        base_result = {"changed": False, "exists": True, "authenticator_user": {"authenticator": "source-slug"}}

        with patch.object(BaseResourceActionPlugin, "run", return_value=base_result):
            result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertFalse(result["exists"])
        self.assertFalse(result["changed"])
        self.assertIn("not requested authenticator", result["msg"])

    def test_exists_passes_when_authenticator_matches(self):
        action = AuthenticatorUserAction.__new__(AuthenticatorUserAction)
        action._task = MagicMock()
        action._task.args = {"authenticator_user_id": "42", "authenticator": "Destination", "state": "exists"}
        action._client = MagicMock()
        action._client.lookup_resource_id.side_effect = [9, 9]
        base_result = {"changed": False, "failed": False, "exists": True, "authenticator_user": {"authenticator": "destination-slug"}}

        with patch.object(BaseResourceActionPlugin, "run", return_value=base_result):
            result = action.run(task_vars={})

        self.assertFalse(result["failed"])
        self.assertTrue(result["exists"])
        self.assertFalse(result["changed"])
        self.assertEqual(
            [call.args for call in action._client.lookup_resource_id.call_args_list],
            [("authenticators", "slug", "destination-slug"), ("authenticators", "name", "Destination")],
        )

    def test_numeric_authenticator_user_id_populates_resource_id(self):
        """A numeric module ID is copied to the generic resource ID."""
        action = AuthenticatorUserAction.__new__(AuthenticatorUserAction)
        resource = AnsibleAuthenticatorUser(authenticator_user_id="42", authenticator="7")
        resource_data = {"authenticator_user_id": "42", "authenticator": "7"}

        action._resolve_lookup(resource, resource_data, {})

        self.assertEqual(resource.id, 42)
        self.assertEqual(resource_data["id"], 42)

    def test_nonnumeric_authenticator_user_id_does_not_populate_resource_id(self):
        """An invalid nonnumeric module ID is left for normal validation."""
        action = AuthenticatorUserAction.__new__(AuthenticatorUserAction)
        resource = AnsibleAuthenticatorUser(authenticator_user_id="invalid", authenticator="7")
        resource_data = {"authenticator_user_id": "invalid", "authenticator": "7"}

        action._resolve_lookup(resource, resource_data, {})

        self.assertIsNone(resource.id)
        self.assertNotIn("id", resource_data)


@pytest.mark.parametrize(
    "module,alias,canonical,extra",
    [("workflow_launch", "workflow_template", "name", {}), ("workflow_job_template_node", "workflow", "workflow_job_template", {"identifier": "leaf"})],
)
def test_real_preparation_normalizes_workflow_aliases(module, alias, canonical, extra):
    """Pass only canonical validated keys into models when aliases are used."""
    from importlib import import_module

    action_type = import_module("ansible_collections.ansible.platform.plugins.action." + module).ActionModule
    action = action_type.__new__(action_type)
    action._task = MagicMock(args={alias: "Workflow", **extra})
    action._display = MagicMock()
    with patch("ansible.plugins.action.ActionBase.run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(MagicMock(), None)):
        prepared = action._prepare_action(None, {})
    assert alias not in prepared["validated_params"]
    assert alias not in prepared["resource_data"]
    model = action.MODEL_CLASS(**prepared["resource_data"])
    assert getattr(model, canonical) == "Workflow"


_RESOURCE_INPUTS = {
    "organization": {"name": "Resource"},
    "job_template": {"name": "Resource"},
    "workflow_job_template": {"name": "Resource"},
    "execution_environment": {"name": "Resource"},
    "group": {"name": "Resource", "inventory": "1"},
    "token": {},
    "job_wait": {"job_id": 1},
    "settings": {"settings": {}},
    "controller_settings": {"settings": {}},
    "notification_template": {"name": "Resource"},
    "job_launch": {"name": "Resource"},
    "inventory": {"name": "Resource", "organization": "1"},
    "host": {"name": "Resource", "inventory": "1"},
    "inventory_source_update": {"name": "Resource", "inventory": "1"},
    "schedule": {"name": "Resource"},
    "inventory_source": {"name": "Resource", "inventory": "1"},
    "project_update": {"name": "Resource"},
}


def _make_resource_action(module, args=None, check_mode=False):
    """Build an action while retaining its real argument validation."""
    cls = import_module("ansible_collections.ansible.platform.plugins.action." + module).ActionModule
    action = cls.__new__(cls)
    action._task = MagicMock(args=dict(_RESOURCE_INPUTS.get(module, {}), **(args or {})), check_mode=check_mode)
    action._display = MagicMock()
    action._display.verbosity = 0
    action._client = MagicMock()
    return action


@pytest.mark.parametrize(
    "state,check_mode,lookups,changed,expected_ids",
    [
        pytest.param("present", False, [None], True, [11], id="create"),
        pytest.param("present", False, [11, None], True, [11, 12], id="existing-first"),
        pytest.param("present", False, [11], False, [11], id="already-present"),
        pytest.param("exists", False, [11], False, [11], id="exists"),
        pytest.param("absent", False, [11], True, [11], id="delete"),
        pytest.param("absent", False, [None], False, [], id="already-absent"),
        pytest.param("present", True, [None], True, [None], id="check-mode-create"),
    ],
)
def test_role_team_assignment_keeps_flat_fields_from_first_assignment(state, check_mode, lookups, changed, expected_ids):
    """Keep the shipped aliases from the first assignment with the full list."""
    module = "role_team_assignment"
    inputs = {"role_definition": "404", "team": "7"}
    object_ids = [str(202 + index) for index in range(len(lookups))]
    action = _make_resource_action(module, {**inputs, "state": state, "assignment_objects": [{"object_id": key} for key in object_ids]}, check_mode)
    manager = action._client

    def execute(operation, module_name, ansible_data):
        if operation == "delete":
            return {}
        object_id = ansible_data["object_id"]
        index = object_ids.index(object_id)
        assignment_id = lookups[index] if operation == "find" else 11 + index
        if assignment_id is None:
            return {}
        return {**inputs, "id": assignment_id, "object_id": object_id, "organization": None, "url": f"/assignments/{assignment_id}/"}

    manager.execute.side_effect = execute
    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    assignments = [{**inputs, "id": assignment_id, "object_id": key} for key, assignment_id in zip(object_ids, expected_ids)]
    expected_flat = assignments[0].copy() if assignments and expected_ids[0] is not None else {}
    for assignment in assignments:
        if assignment["id"] is not None:
            assignment["organization"] = None
    primary = assignments[0].copy() if assignments else {}
    if state == "exists":
        primary["exists"] = True
        expected_flat["exists"] = True
    assert result == {"changed": changed, "failed": False, module: primary, "assignments": assignments, **expected_flat}


@pytest.mark.parametrize(
    "module",
    [
        "controller_credential",
        "controller_credential_type",
        "controller_project",
        "controller_credential_input_source",
        "decision_environment",
        "eda_controller_token",
        "eda_credential",
        "eda_credential_input_source",
        "eda_credential_type",
        "eda_project",
        "event_stream",
        "execution_environment",
        "group",
        "host",
        "instance",
        "instance_group",
        "inventory",
        "inventory_source",
        "job_template",
        "notification_template",
        "rulebook_activation",
        "rulebook_activation_copy",
        "schedule",
        "workflow_job_template",
        "workflow_job_template_node",
    ],
)
def test_controller_and_eda_modules_do_not_advertise_enforced_state(module):
    source = (Path("plugins/modules") / f"{module}.py").read_text()

    assert "enforced" not in source


@pytest.mark.parametrize(
    ("module", "common", "option", "valid", "invalid", "error_field"),
    [
        ("workflow_job_template", {"name": "Flow"}, "workflow_nodes", [{"identifier": "start"}], [{}], "identifier"),
        ("workflow_job_template_node", {"identifier": "review", "workflow_job_template": "Flow"}, "approval_node", {"name": "Review"}, {}, "name"),
        ("bulk_host_create", {"inventory": "Inventory"}, "hosts", [{"name": "host1"}], [{"enabled": False}], "name"),
        ("bulk_job_launch", {}, "jobs", [{"unified_job_template": 42}], [{"unified_job_template": 42, "verbosity": 6}], "verbosity"),
        (
            "rulebook_activation",
            {"name": "Activation"},
            "event_streams",
            [{"event_stream": "stream", "source_index": 0}],
            [{"event_stream": "stream", "source_index": "invalid"}],
            "source_index",
        ),
        (
            "role_team_assignment",
            {"team": "Admins", "role_definition": "Inventory Admin"},
            "assignment_objects",
            [{"object_id": 7}],
            [{"object_id": "bad"}],
            "object_id",
        ),
    ],
)
def test_real_module_validation_enforces_nested_options(module, common, option, valid, invalid, error_field):
    action = _make_resource_action(module, {**common, option: valid})
    action._validate_action_input()

    action._task.args[option] = invalid
    with pytest.raises(AnsibleError, match=f"Input validation failed:.*{error_field}"):
        action._validate_action_input()


def test_shared_argspec_validates_multiple_levels_without_restricting_free_form_data():
    action = _make_resource_action("workflow_job_template")
    docs = """
options:
  group:
    type: dict
    suboptions:
      members:
        type: list
        elements: dict
        suboptions:
          port:
            type: int
            required: true
          variables:
            type: dict
"""
    spec = action._build_argspec_from_docs(docs)
    variables = {"custom": {"arbitrary_input": False}}
    inputs = {"group": {"members": [{"port": "443", "variables": variables}]}}

    assert action._validate_data(inputs, spec, "input").validated_parameters == {"group": {"members": [{"port": 443, "variables": variables}]}}


def _resource_transform(module):
    """Load the concrete transform for a resource."""
    service, version = ("gateway", "1") if module == "organization" else ("controller", "2")
    imported = import_module(f"ansible_collections.ansible.platform.plugins.plugin_utils.api.{service}.v{version}.{module}")
    return next(value for name, value in vars(imported).items() if name.endswith("TransformMixin_v" + version))


@pytest.mark.parametrize("module", _RESOURCE_INPUTS)
def test_real_validation_retains_canonical_inputs_and_removes_alias_keys(module):
    """Normalize supported aliases through actual Ansible argument validation."""
    action = _make_resource_action(module)
    baseline = action._validate_action_input()
    specs = baseline.argspec["argument_spec"]
    for canonical, spec in specs.items():
        if canonical in action._AUTH_PARAMS:
            continue
        for alias in spec.get("aliases", []):
            value = {"bool": False, "dict": {}, "list": []}.get(spec.get("type"), "Resource")
            args = dict(_RESOURCE_INPUTS[module])
            args.pop(canonical, None)
            args[alias] = value
            action._task.args = args
            validated = action._validate_action_input().validated_params
            assert alias not in validated
            assert validated[canonical] == value


@pytest.mark.parametrize(
    "module",
    ["organization", "workflow_job_template", "execution_environment", "group", "notification_template", "inventory", "host", "inventory_source", "schedule"],
)
def test_empty_description_round_trip_does_not_predict_an_update(module):
    """Preserve stored empty descriptions when comparing repeated tasks."""
    action = _make_resource_action(module)
    transform = _resource_transform(module)
    raw = {"id": 7, "name": "Resource", "description": "", "inventory": 1, "organization": 1}
    manager = MagicMock()
    manager.search_api.return_value = {"id": 1, "name": "Resource"}
    manager.lookup_organization_names.return_value = ["Resource"]
    current = asdict(transform.from_api(raw, {"manager": manager}))
    assert current["description"] == ""
    assert not action._should_update({"description": ""}, current)


@pytest.mark.parametrize("check_mode", [False, True])
def test_http_port_numeric_id_with_empty_new_name_is_unchanged(check_mode):
    """An empty new_name does not rename an HTTP port found by numeric ID."""
    action = _make_resource_action("http_port", {"name": "7", "new_name": ""}, check_mode)
    manager = action._client
    manager.execute.return_value = {"id": 7, "name": "https", "number": 443}

    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    assert not result["failed"], result
    assert not result["changed"]
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find"]


@pytest.mark.parametrize(
    "module,args,current,fields",
    [
        (
            "application",
            {"name": "App", "organization": "1", "algorithm": ""},
            {"id": 7, "name": "App", "organization": 1, "algorithm": "HS256"},
            {"algorithm": ""},
        ),
        (
            "workflow_job_template",
            {"name": "Flow", "job_tags": "", "skip_tags": ""},
            {"id": 7, "name": "Flow", "job_tags": "deploy", "skip_tags": "never"},
            {"job_tags": "", "skip_tags": ""},
        ),
    ],
)
def test_empty_clearable_strings_reach_the_update_patch_body(module, args, current, fields):
    """Explicit empty strings reach PATCH after a real find and action update."""
    action = _make_resource_action(module, args)
    manager = action._client
    manager.execute.side_effect = [current, {"id": 7, "name": current["name"], "changed": True}]

    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    assert not result["failed"], result
    assert result["changed"]
    calls = [call.kwargs for call in manager.execute.call_args_list]
    assert [call["operation"] for call in calls] == ["find", "update"]

    registry = APIVersionRegistry()
    service = registry.get_service_for_module(module)
    model, _api_model, transform = DynamicClassLoader(registry).load_classes_for_module(module, registry.get_latest_version(service))
    update_data = calls[-1]["ansible_data"]
    context = TransformContext(
        manager=manager,
        session=None,
        cache={},
        api_version=registry.get_latest_version(service),
        service=service,
        operation="update",
    )
    api_data = transform.from_ansible_data(model(**update_data), context)
    endpoint = transform.get_endpoint_operations()["update"]
    path, payload = build_endpoint_request(endpoint, api_data, context, omit_empty_strings=True)

    assert endpoint.method == "PATCH"
    assert path.endswith("/7/")
    assert {field: payload[field] for field in fields} == fields


def test_clearable_empty_string_updates_digit_only_current_value():
    """A clearable empty string is not confused with a numeric FK name."""
    action = _make_resource_action("workflow_job_template", {"name": "Flow", "limit": ""})
    assert action._should_update({"limit": ""}, {"id": 7, "name": "Flow", "limit": "123"})


@pytest.mark.parametrize(
    "module,field", [("schedule", "inventory"), ("schedule", "execution_environment"), ("workflow_job_template_node", "execution_environment")]
)
@pytest.mark.parametrize("current,changed", [(None, False), ("", False), (7, True), ("7", True), ("Existing", True)])
def test_nullable_reference_clear_is_idempotent_after_api_returns_null(module, field, current, changed):
    """Clear assigned relationships, including numeric-string IDs, but retain cleared values."""
    action = _make_resource_action(module)
    assert action._should_update({field: ""}, {field: current}) is changed


@pytest.mark.parametrize(
    "module,inputs,defaults,stored",
    [
        ("application", {"organization": "1"}, {"pkce_required": True}, {"pkce_required": False}),
        ("authenticator", {}, {"remove_users": True, "configuration": {}}, {"remove_users": False, "configuration": {"KEY": "value"}}),
        ("authenticator_map", {"authenticator": "2"}, {"revoke": False}, {"revoke": True}),
        ("http_port", {"number": 8443}, {"use_https": False, "is_api_port": False}, {"use_https": True, "is_api_port": True}),
        (
            "route",
            {},
            {"is_service_https": False, "enable_gateway_auth": True, "enable_mtls": False},
            {"is_service_https": True, "enable_gateway_auth": False, "enable_mtls": True},
        ),
        (
            "service",
            {},
            {"is_service_https": False, "enable_gateway_auth": True, "enable_mtls": False},
            {"is_service_https": True, "enable_gateway_auth": False, "enable_mtls": True},
        ),
        ("ui_plugin_route", {}, {"is_service_https": False}, {"is_service_https": True}),
        ("execution_environment", {}, {"pull": "missing"}, {"pull": "always"}),
        ("decision_environment", {"image_url": "image"}, {"pull_policy": "always"}, {"pull_policy": "missing"}),
    ],
)
def test_present_defaults_apply_to_create_and_explicit_updates(module, inputs, defaults, stored):
    """Verify omission through runtime validation, state comparison, and API request building."""
    registry = APIVersionRegistry()
    service = registry.get_service_for_module(module)
    model, _api_model, transform = DynamicClassLoader(registry).load_classes_for_module(module, registry.get_latest_version(service))
    action = _make_resource_action(module, {"name": "Resource", **inputs})
    manager = action._client
    manager.lookup_resource_id.return_value = 2
    manager.search_api.return_value = {}
    current = {"id": 7, "name": "Resource", **inputs, **stored}

    def run(args=None, *, check_mode=False, exists=True):
        action._task.args = {"name": "Resource", **inputs, **(args or {})}
        action._task.check_mode = check_mode
        manager.execute.reset_mock()
        manager.execute.side_effect = lambda operation, **_: (current if exists else {}) if operation == "find" else {"id": 7, "changed": True}
        with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
            result = action.run()
        assert not result["failed"], result
        return result["changed"], [call.kwargs for call in manager.execute.call_args_list if call.kwargs["operation"] != "find"]

    def audited_request_fields(write):
        operation = write["operation"]
        context = {"operation": operation, "manager": manager}
        api_data = transform.from_ansible_data(model(**write["ansible_data"]), context)
        endpoint = next(endpoint for endpoint in transform.get_endpoint_operations().values() if endpoint.required_for == operation)
        _request_path, payload = build_endpoint_request(endpoint, api_data)
        return {key: payload[key] for key in defaults if key in payload}

    assert run() == (False, [])
    assert run({"new_name": "Updated"}, check_mode=True) == (True, [])
    changed, (write,) = run({"new_name": "Updated"})
    assert changed and write["operation"] == "update"
    assert audited_request_fields(write) == {}

    changed, (write,) = run(defaults)
    assert changed and write["operation"] == "update"
    assert audited_request_fields(write) == defaults

    changed, (write,) = run(exists=False)
    assert changed and write["operation"] == "create"
    assert audited_request_fields(write) == defaults


@pytest.mark.parametrize(
    "options,expected",
    [({}, {}), ({"remove_users": False}, {"remove_users": False}), ({"remove_members": False}, {"remove_users": False})],
)
def test_present_direct_id_update_omits_defaults(options, expected):
    """A validated ID bypasses the name lookup and still keeps the update sparse."""
    action = _make_resource_action("authenticator", {"name": "Auth", "id": 7, "create_objects": False, **options})
    argspec = action._build_argspec_from_docs(action._get_documentation())
    argspec["argument_spec"]["id"] = {"type": "int"}
    argspec["argument_spec"]["remove_users"]["aliases"] = ["remove_members"]
    manager = action._client
    manager.execute.return_value = {"id": 7, "changed": True}

    with (
        patch.object(ActionBase, "run", return_value={}),
        patch.object(action, "_build_argspec_from_docs", return_value=argspec),
        patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)),
    ):
        result = action.run()

    assert not result["failed"], result
    manager.execute.assert_called_once()
    request = manager.execute.call_args.kwargs
    data = request["ansible_data"]
    audited = {key: data[key] for key in ("remove_users", "configuration") if key in data}
    assert (request["operation"], data["id"], data["create_objects"], audited) == ("update", 7, False, expected)


@pytest.mark.parametrize(
    "module,inputs,resource,existing,state,nested_only",
    [
        pytest.param(
            "organization",
            {"name": "Engineering", "description": "New organization"},
            {"id": 42, "name": "Engineering", "description": "New organization", "max_hosts": 100},
            {},
            "present",
            {"max_hosts"},
            id="organization-create",
        ),
        pytest.param(
            "user",
            {"username": "alice", "first_name": "Alice"},
            {"id": 42, "username": "alice", "first_name": "Alice", "last_name": "Smith", "email": "alice@example.com"},
            {"id": 42, "username": "alice", "first_name": "Al"},
            "present",
            set(),
            id="user-update",
        ),
        pytest.param(
            "authenticator",
            {"name": "Local", "type": "ansible_base.authentication.authenticator_plugins.local"},
            {
                "id": 42,
                "name": "Local",
                "slug": "local",
                "type": "ansible_base.authentication.authenticator_plugins.local",
                "enabled": False,
                "configuration": {},
            },
            {},
            "present",
            set(),
            id="authenticator-create",
        ),
        pytest.param(
            "feature_flag",
            {"name": "FEATURE_EXAMPLE_ENABLED", "value": "True"},
            {"id": 42, "name": "FEATURE_EXAMPLE_ENABLED", "value": "True"},
            {"id": 42, "name": "FEATURE_EXAMPLE_ENABLED", "value": "False"},
            "enforced",
            set(),
            id="feature-flag-enforced-update",
        ),
    ],
)
def test_gateway_write_preserves_shipped_flat_resource_fields(module, inputs, resource, existing, state, nested_only):
    """Return the shipped write aliases alongside the nested resource."""
    action = _make_resource_action(module, {**inputs, "state": state})
    manager = action._client
    manager.execute.side_effect = [existing, {**resource, "changed": True, "url": "/resource/42/", "summary_fields": {}}]

    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    expected_flat = {key: value for key, value in resource.items() if key not in nested_only}
    assert result == {"changed": True, "failed": False, module: resource, **expected_flat}


@pytest.mark.parametrize(
    "state,check_mode,existing,writes,expected",
    [
        pytest.param("exists", False, True, [], {"changed": False, "exists": True, "id": 42}, id="exists"),
        pytest.param("present", False, False, ["create"], {"changed": True, "id": 42}, id="create"),
        pytest.param("present", False, True, ["update"], {"changed": True, "id": 42}, id="update"),
        pytest.param("present", True, True, [], {"changed": True, "id": 42}, id="present-check-mode"),
    ],
)
def test_controller_credential_input_source_flat_result_contract(state, check_mode, existing, writes, expected):
    """Preserve the earlier aliases for credential input source tasks."""
    module = "controller_credential_input_source"
    identity = {"input_field_name": "password", "target_credential": "10", "source_credential": "20"}
    action = _make_resource_action(module, {**identity, "description": "Desired", "state": state}, check_mode)
    manager = action._client
    current = {**identity, "description": "Existing", "id": 42} if existing else {}
    manager.execute.side_effect = [current, {**identity, "description": "Desired", "id": 42, "changed": True}]

    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    assert not result["failed"], result
    assert result[module]["id"] == 42
    assert {key: value for key, value in result.items() if key != module} == {"failed": False, **expected}
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find", *writes]


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("description,changed", [("existing", True), ("123", True), ("", False)])
def test_team_enforced_detects_an_omitted_reset(description, changed, check_mode):
    """Predict or apply a reset when the description is the only difference."""
    action = _make_resource_action("team", {"name": "Team", "organization": "1", "state": "enforced"}, check_mode)
    manager = action._client
    manager.execute.side_effect = [{"id": 7, "name": "Team", "organization": "1", "description": description}, {"id": 7, "description": "", "changed": True}]
    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    assert not result["failed"], result
    calls = [call.kwargs for call in manager.execute.call_args_list]
    assert (result["failed"], result["changed"], [call["operation"] for call in calls]) == (
        False,
        changed,
        ["find", "update"] if changed and not check_mode else ["find"],
    )
    if changed and not check_mode:
        write = calls[-1]["ansible_data"]
        registry = APIVersionRegistry()
        model, _api_model, transform = DynamicClassLoader(registry).load_classes_for_module("team", registry.get_latest_version("gateway"))
        api_data = transform.from_ansible_data(model(**write), {"operation": "update"})
        assert build_endpoint_request(transform.get_endpoint_operations()["update"], api_data) == (
            "/api/gateway/v1/teams/7/",
            {"name": "Team", "description": "", "organization": 1},
        )


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("state,existing,operation", [("present", False, "create"), ("enforced", False, "create"), ("absent", True, "delete")])
def test_feature_flag_rejects_unsupported_lifecycle_operations(state, existing, operation, check_mode):
    """A check-mode run must not predict a create or delete that Gateway cannot perform."""
    action = _make_resource_action("feature_flag", {"name": "FEATURE_EXAMPLE_ENABLED", "value": "True", "state": state}, check_mode)
    manager = action._client
    manager.execute.return_value = {"id": 7, "name": "FEATURE_EXAMPLE_ENABLED"} if existing else {}
    with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
        result = action.run()

    assert result["failed"] and not result.get("changed"), result
    assert result["msg"] == f"feature_flag does not support the {operation} operation"
    assert [call.kwargs["operation"] for call in manager.execute.call_args_list] == ["find"]


if __name__ == "__main__":
    unittest.main()
