# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Unit tests for the service_key action plugin."""

import unittest
from unittest.mock import MagicMock, patch

from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.service_key import ActionModule


class TestServiceKeyAction(unittest.TestCase):
    def test_present_returns_gateway_error_when_service_key_is_missing(self):
        action = ActionModule.__new__(ActionModule)
        action._task = MagicMock()
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.side_effect = [
            None,
            ValueError("405 Client Error\nResponse body: {'detail': 'Service keys cannot be created through this endpoint.'}"),
        ]
        prepared = {
            "result": {},
            "argspec": {"argument_spec": {"name": {}, "is_active": {}}},
            "validated_params": {"name": "missing-key", "is_active": True, "state": "present"},
            "resource_data": {"name": "missing-key", "is_active": True},
            "write_only_data": {},
            "manager": manager,
        }

        with patch.object(action, "_prepare_action", return_value=prepared):
            with patch.object(action, "_resolve_lookup"):
                result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertIn("405 Client Error", result["msg"])
        self.assertIn("Service keys cannot be created through this endpoint.", result["msg"])
        manager.execute.assert_any_call(
            operation="find",
            module_name="service_key",
            ansible_data={"name": "missing-key", "is_active": True},
        )
        create_call = manager.execute.call_args_list[1].kwargs
        self.assertEqual(create_call["operation"], "create")
        self.assertEqual(create_call["module_name"], "service_key")
        self.assertEqual(create_call["ansible_data"]["name"], "missing-key")
        self.assertIs(create_call["ansible_data"]["is_active"], True)

    def test_update_keeps_returned_secret_flat_when_deprecated_input_is_supplied(self):
        action = ActionModule.__new__(ActionModule)
        action._task = MagicMock(args={"name": "existing-key", "is_active": True, "secret": "unused-input"}, check_mode=False)
        action._display = MagicMock(verbosity=0)
        manager = MagicMock()
        resource = {"id": 7, "name": "existing-key", "is_active": True}
        manager.execute.side_effect = [
            {**resource, "is_active": False},
            {**resource, "changed": True, "secret": "mock-returned-value"},
        ]

        with patch.object(ActionBase, "run", return_value={}), patch.object(action, "_get_or_spawn_manager", return_value=(manager, None)):
            result = action.run(task_vars={})

        expected_result = {
            "changed": True,
            "failed": False,
            "service_key": resource,
            **resource,
            "secret": "mock-returned-value",
            "deprecations": [
                {
                    "msg": "The 'secret' option is deprecated and ignored. It will be removed in ansible.platform 4.0.0.",
                    "version": "4.0.0",
                    "collection_name": "ansible.platform",
                }
            ],
        }
        self.assertEqual(result, expected_result)


if __name__ == "__main__":
    unittest.main()
