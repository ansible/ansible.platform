# (c) 2026 Ansible Platform Collection Contributors

from __future__ import absolute_import, division, print_function

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock


class TestSettingsAction(unittest.TestCase):
    def _action(self, sdk_result=None, *, check_mode=False, error=None):
        from ansible_collections.ansible.platform.plugins.action.settings import ActionModule

        action = ActionModule.__new__(ActionModule)
        action._display = MagicMock()
        action._task = SimpleNamespace(check_mode=check_mode)
        manager = MagicMock()
        if error is not None:
            manager.execute.side_effect = error
        else:
            manager.execute.return_value = sdk_result
        action._prepare_action = MagicMock(
            return_value={
                "result": {},
                "validated_params": {"settings": {"API_TOKEN": "submitted-secret"}},
                "manager": manager,
            }
        )
        return action, manager

    def test_marks_settings_input_no_log(self):
        from ansible_collections.ansible.platform.plugins.action.settings import ActionModule

        action = ActionModule.__new__(ActionModule)
        argspec = action._build_argspec_from_docs(action._get_documentation())

        self.assertTrue(argspec["argument_spec"]["settings"]["no_log"])

    def test_redacts_every_settings_result_map_for_changed_unchanged_and_check_mode(self):
        from ansible_collections.ansible.platform.plugins.action.settings import ActionModule

        sdk_result = {
            "settings": {
                "API_TOKEN": "current-secret",
                "MAX_RETRIES": 5,
                "gateway_token_name": "automation token",
                "gateway_access_token_expiration": 6000,
                "password_min_length": 12,
                "AUTH": {"CLIENT_SECRET": "nested-secret"},
            },
            "old_values": {"API_TOKEN": "old-secret", "MAX_RETRIES": 4, "password_min_length": 10},
            "new_values": {"API_TOKEN": "requested-secret", "MAX_RETRIES": 5, "password_min_length": 12},
            "changed": True,
        }
        expected = {
            "settings": {
                "API_TOKEN": "$redacted$",
                "MAX_RETRIES": 5,
                "gateway_token_name": "automation token",
                "gateway_access_token_expiration": 6000,
                "password_min_length": 12,
                "AUTH": {"CLIENT_SECRET": "$redacted$"},
            },
            "old_values": {"API_TOKEN": "$redacted$", "MAX_RETRIES": 4, "password_min_length": 10},
            "new_values": {"API_TOKEN": "$redacted$", "MAX_RETRIES": 5, "password_min_length": 12},
            "changed": True,
        }

        for changed, check_mode in ((True, False), (False, False), (True, True), (False, True)):
            with self.subTest(changed=changed, check_mode=check_mode):
                current_result = {**sdk_result, "changed": changed}
                action = ActionModule.__new__(ActionModule)
                action._display = MagicMock()
                action._task = SimpleNamespace(check_mode=check_mode)
                manager = MagicMock()
                manager.execute.return_value = current_result
                action._prepare_action = MagicMock(
                    return_value={
                        "result": {},
                        "validated_params": {"settings": {"API_TOKEN": "submitted-secret"}},
                        "manager": manager,
                    }
                )

                result = action.run(task_vars={})

                expected_result = {**expected, "changed": changed}
                self.assertEqual(result["settings"], expected_result)
                self.assertEqual(result["changed"], changed)
                manager.execute.assert_called_once()

    def test_error_result_and_verbose_log_do_not_expose_exception_text(self):
        action, _ = self._action(error=ValueError("request failed for submitted-secret"))
        action._display.verbosity = 3

        result = action.run(task_vars={})

        self.assertTrue(result["failed"])
        self.assertEqual(result["msg"], "Gateway settings operation failed: ValueError")
        self.assertNotIn("submitted-secret", repr(result))
        self.assertNotIn("exception", result)
        self.assertNotIn("submitted-secret", repr(action._display.vvv.call_args))


if __name__ == "__main__":
    unittest.main()
