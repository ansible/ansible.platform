"""Tests for token results and deletion constraints."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ansible.plugins.action import ActionBase
from ansible_collections.ansible.platform.plugins.action.token import ActionModule


class TestTokenDeleteValidation(unittest.TestCase):
    """Validate deletion arguments through the real action argument spec."""

    def test_invalid_delete_arguments_fail_before_manager_start(self):
        """Reject missing and conflicting deletion identifiers."""
        for identifiers in ({}, {"existing_token": {"id": 42}, "existing_token_id": "42"}):
            with self.subTest(identifiers=identifiers):
                action = ActionModule.__new__(ActionModule)
                action._task = MagicMock()
                action._task.args = {"state": "absent", **identifiers}
                action._task.check_mode = False
                action._display = MagicMock()
                action._display.verbosity = 0
                action._get_or_spawn_manager = MagicMock()

                with patch.object(ActionBase, "run", return_value={}):
                    result = action.run(task_vars={})

                self.assertTrue(result["failed"])
                self.assertIn("existing_token", result["msg"])
                action._get_or_spawn_manager.assert_not_called()

    def test_missing_token_id_fails_instead_of_silent_noop(self):
        """An empty or null token id must fail, not silently report changed=False."""
        for identifiers in ({"existing_token": {"id": None}}, {"existing_token": {"id": ""}}, {"existing_token": {}}):
            with self.subTest(identifiers=identifiers):
                action = ActionModule.__new__(ActionModule)
                action._task = MagicMock()
                action._task.args = {"state": "absent", **identifiers}
                action._task.check_mode = False
                action._display = MagicMock()
                action._display.verbosity = 0
                manager = MagicMock()
                action._get_or_spawn_manager = MagicMock(return_value=(manager, None))

                with patch.object(ActionBase, "run", return_value={}):
                    result = action.run(task_vars={})

                self.assertTrue(result["failed"])
                self.assertFalse(result["changed"])
                manager.execute.assert_not_called()

    def test_each_identifier_form_can_delete_in_check_mode(self):
        """Accept either supported identifier without performing deletion."""
        for identifiers in ({"existing_token": {"id": 42}}, {"existing_token_id": "42"}):
            with self.subTest(identifiers=identifiers):
                action = ActionModule.__new__(ActionModule)
                action._task = MagicMock()
                action._task.args = {"state": "absent", **identifiers}
                action._task.check_mode = True
                action._display = MagicMock()
                action._display.verbosity = 0
                manager = MagicMock()
                action._get_or_spawn_manager = MagicMock(return_value=(manager, None))

                with patch.object(ActionBase, "run", return_value={}):
                    result = action.run(task_vars={})

                self.assertFalse(result["failed"])
                self.assertTrue(result["changed"])
                self.assertEqual(result["token"]["id"], 42)
                manager.execute.assert_not_called()


class TestTokenCreateResult(unittest.TestCase):
    def test_create_keeps_shipped_flat_fields_and_sets_documented_fact(self):
        token_fact = {
            "id": 42,
            "token": "mock-token",
            "description": "test token",
            "scope": "read write",
            "created": "2026-01-01T00:00:00Z",
            "modified": "2026-01-01T00:00:00Z",
            "url": "/api/gateway/v1/tokens/42/",
        }
        flat_fields = {**token_fact, "application": "7"}
        action = ActionModule.__new__(ActionModule)
        action._task = MagicMock()
        action._task.args = {"state": "present"}
        action._task.check_mode = False
        action._display = MagicMock()
        action._display.verbosity = 0
        manager = MagicMock()
        manager.execute.return_value = {**flat_fields, "state": "present", "changed": True}
        action._get_or_spawn_manager = MagicMock(return_value=(manager, None))

        with patch.object(ActionBase, "run", return_value={}):
            with patch.object(
                action,
                "_validate_action_input",
                return_value=SimpleNamespace(validated_params={"state": "present", "description": "test token", "scope": ["read", "write"]}),
            ):
                result = action.run(task_vars={})

        expected_result = {
            "changed": True,
            "failed": False,
            **flat_fields,
            "ansible_facts": {"aap_token": token_fact},
            "_ansible_facts_cacheable": False,
        }
        self.assertEqual(result, expected_result)
