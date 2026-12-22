# (c) 2025 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Unit tests for the bulk_host_create action plugin."""

import json
import unittest
from unittest.mock import MagicMock, patch

from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.bulk_host_create import ActionModule
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError


class TestBulkHostCreateAction(unittest.TestCase):
    def _make_action(self, check_mode=False):
        action = ActionModule.__new__(ActionModule)
        action._task = MagicMock()
        action._task.args = {}
        action._task.check_mode = check_mode
        action._display = MagicMock()
        action._display.verbosity = 0
        return action

    def test_successful_bulk_create(self):
        action = self._make_action()
        manager = MagicMock()
        manager.lookup_resource_id.return_value = 42
        manager.launch_resource.return_value = {"created": 2}

        hosts = [
            {"name": "host1.example.com", "description": None, "enabled": False},
            {"name": "host2.example.com"},
        ]
        action._task.args = {"inventory": "My Inventory", "hosts": hosts}

        with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
            result = action.run(task_vars={})

        self.assertTrue(result["changed"])
        self.assertFalse(result.get("failed", False))
        manager.lookup_resource_id.assert_called_once_with("inventories", "name", "My Inventory", service="controller", require_unique=True)
        manager.launch_resource.assert_called_once_with(
            "/api/controller/v2/bulk/host_create/",
            {
                "inventory": 42,
                "hosts": [
                    {"name": "host1.example.com", "description": None, "enabled": False},
                    {"name": "host2.example.com"},
                ],
            },
            service="controller",
            retry=False,
        )

    def test_check_mode_validates_inventory(self):
        action = self._make_action(check_mode=True)
        manager = MagicMock()
        manager.lookup_resource_id.return_value = 42

        hosts = [{"name": "host1.example.com"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "TestInv", "hosts": hosts},
            "resource_data": {"inventory": "TestInv", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertTrue(result["changed"])
        self.assertFalse(result.get("failed", False))
        self.assertIn("Would create 1 host(s)", result["msg"])
        manager.lookup_resource_id.assert_called_once()
        manager.launch_resource.assert_not_called()

    def test_check_mode_fails_on_bad_inventory(self):
        action = self._make_action(check_mode=True)
        manager = MagicMock()
        manager.lookup_resource_id.side_effect = ValueError("Resource 'inventories' with name=bad not found")

        hosts = [{"name": "host1.example.com"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "bad", "hosts": hosts},
            "resource_data": {"inventory": "bad", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertIn("not found", result["msg"])

    def test_variables_serialized_to_json(self):
        action = self._make_action()
        manager = MagicMock()
        manager.lookup_resource_id.return_value = 10
        manager.launch_resource.return_value = {}

        hosts = [
            {"name": "h1", "variables": {"ansible_host": "1.2.3.4", "foo": "bar"}},
            {"name": "h2"},
        ]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "inv1", "hosts": hosts},
            "resource_data": {"inventory": "inv1", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            action.run(task_vars={})

        submitted_hosts = manager.launch_resource.call_args.args[1]["hosts"]
        self.assertIsInstance(submitted_hosts[0]["variables"], str)
        self.assertIn("ansible_host", submitted_hosts[0]["variables"])
        self.assertNotIn("variables", submitted_hosts[1])

    def test_inventory_by_id(self):
        action = self._make_action()
        manager = MagicMock()
        manager.lookup_resource_id.return_value = 99
        manager.launch_resource.return_value = {}

        hosts = [{"name": "h1"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "99", "hosts": hosts},
            "resource_data": {"inventory": "99", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertFalse(result.get("failed", False))
        manager.lookup_resource_id.assert_called_once_with("inventories", "name", "99", service="controller", require_unique=True)

    def test_api_error_reported(self):
        action = self._make_action()
        manager = MagicMock()
        manager.lookup_resource_id.return_value = 42
        manager.launch_resource.side_effect = ValueError("Bulk host create failed (HTTP 400): bad request")

        hosts = [{"name": "h1"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "inv1", "hosts": hosts},
            "resource_data": {"inventory": "inv1", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertIn("Bulk host create failed", result["msg"])
        self.assertNotIn("response", result)

    def test_api_error_includes_structured_response(self):
        action = self._make_action()
        manager = MagicMock()
        manager.launch_resource.side_effect = APIError(
            message="API request failed: HTTP 400",
            details={"status_code": 400, "response_body": b'{"hosts":{"0":{"name":["Host with this Name already exists."]}}}'},
            status_code=400,
        )
        hosts = [{"name": "dup"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "inv1", "hosts": hosts},
            "resource_data": {"inventory": "inv1", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertEqual(
            result,
            {
                "failed": True,
                "msg": "API request failed: HTTP 400",
                "response": {
                    "status_code": 400,
                    "json": {"hosts": {"0": {"name": ["Host with this Name already exists."]}}},
                },
            },
        )

    def test_api_error_preserves_validation_json_over_500_bytes(self):
        """Regression for AAP-105981 truncated Controller validation bodies."""
        payload = {"hosts": {str(i): {"name": [f"Host with this Name already exists for index {i}."]} for i in range(12)}}
        body = json.dumps(payload)
        self.assertGreater(len(body), 500)

        action = self._make_action()
        manager = MagicMock()
        manager.launch_resource.side_effect = APIError(
            message="API request failed: HTTP 400",
            details={"status_code": 400, "response_body": body.encode("utf-8")},
            status_code=400,
        )
        hosts = [{"name": "dup"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "inv1", "hosts": hosts},
            "resource_data": {"inventory": "inv1", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertEqual(
            result,
            {
                "failed": True,
                "msg": "API request failed: HTTP 400",
                "response": {"status_code": 400, "json": payload},
            },
        )

    def test_api_error_preserves_plain_text_response(self):
        action = self._make_action()
        manager = MagicMock()
        manager.launch_resource.side_effect = APIError(
            message="API request failed: HTTP 400",
            details={"status_code": 400, "response_body": "Invalid host payload"},
            status_code=400,
        )
        hosts = [{"name": "h1"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "inv1", "hosts": hosts},
            "resource_data": {"inventory": "inv1", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertEqual(
            result,
            {
                "failed": True,
                "msg": "API request failed: HTTP 400",
                "response": {"status_code": 400, "text": "Invalid host payload"},
            },
        )

    def test_http_error_includes_response_body(self):
        action = self._make_action()
        manager = MagicMock()
        http_error = Exception("403 Forbidden")
        http_error.response = MagicMock(status_code=403)
        http_error.response.json.return_value = {"detail": "Permission denied"}
        manager.launch_resource.side_effect = http_error
        hosts = [{"name": "h1"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "inv1", "hosts": hosts},
            "resource_data": {"inventory": "inv1", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertEqual(
            result,
            {
                "failed": True,
                "msg": "403 Forbidden",
                "response": {"status_code": 403, "json": {"detail": "Permission denied"}},
            },
        )

    def test_inventory_not_found_error(self):
        action = self._make_action()
        manager = MagicMock()
        manager.lookup_resource_id.side_effect = ValueError("Resource 'inventories' with name=nonexistent not found")

        hosts = [{"name": "h1"}]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"inventory": {}, "hosts": {}}},
            "validated_params": {"inventory": "nonexistent", "hosts": hosts},
            "resource_data": {"inventory": "nonexistent", "hosts": hosts},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertIn("not found", result["msg"])


if __name__ == "__main__":
    unittest.main()
