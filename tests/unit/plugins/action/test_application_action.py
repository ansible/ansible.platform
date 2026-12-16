"""Tests for application action results and change detection."""

import unittest
from unittest.mock import MagicMock, patch

import pytest
from ansible_collections.ansible.platform.plugins.action.application import ActionModule


class TestApplicationActionOutput(unittest.TestCase):
    def test_unchanged_results_split_both_redirect_uri_fields(self):
        for state in ("present", "enforced"):
            with self.subTest(state=state):
                action = ActionModule.__new__(ActionModule)
                action._task = MagicMock()
                action._task.check_mode = False
                action._display = MagicMock()
                action._display.verbosity = 0
                manager = MagicMock()
                manager.execute.return_value = {
                    "id": 7,
                    "name": "example",
                    "redirect_uris": "https://one.example/callback?scope=read,write https://two.example/callback",
                    "post_logout_redirect_uris": "https://one.example/logout?state=a,b https://two.example/logout",
                }
                prepared = {
                    "result": {},
                    "argspec": {
                        "argument_spec": {
                            "name": {},
                            "redirect_uris": {"type": "list", "elements": "str"},
                            "post_logout_redirect_uris": {"type": "list", "elements": "str"},
                        }
                    },
                    "validated_params": {"name": "example", "state": state},
                    "resource_data": {"name": "example"},
                    "write_only_data": {},
                    "manager": manager,
                }

                with patch.object(action, "_prepare_action", return_value=prepared):
                    with patch.object(action, "_should_update", return_value=False):
                        result = action.run(task_vars={})

                redirect_uris = ["https://one.example/callback?scope=read,write", "https://two.example/callback"]
                post_logout_uris = ["https://one.example/logout?state=a,b", "https://two.example/logout"]
                self.assertFalse(result["changed"])
                self.assertEqual(result["redirect_uris"], redirect_uris)
                self.assertEqual(result["post_logout_redirect_uris"], post_logout_uris)
                self.assertEqual(result["application"]["redirect_uris"], redirect_uris)
                self.assertEqual(result["application"]["post_logout_redirect_uris"], post_logout_uris)
                manager.execute.assert_called_once_with(operation="find", module_name="application", ansible_data={"name": "example"})


@pytest.mark.parametrize(
    ("options", "changed"),
    [
        pytest.param({"organization": "Default", "user": "owner"}, False, id="same_named_references"),
        pytest.param({"organization": "1", "user": "7"}, False, id="same_numeric_references"),
        pytest.param({"organization": "1", "new_organization": "Default"}, False, id="same_organization_move_target"),
        pytest.param({"organization": "Default", "new_organization": "Engineering"}, True, id="different_organization_move_target"),
        pytest.param({"organization": "1", "user": "new-owner"}, True, id="different_named_user"),
        pytest.param({"organization": "1", "description": "New description"}, True, id="different_description"),
    ],
)
def test_check_mode_predicts_changes_to_existing_application(options, changed):
    action = ActionModule.__new__(ActionModule)
    action._task = MagicMock(check_mode=True)
    action._display = MagicMock(verbosity=0)
    manager = MagicMock()
    action._client = manager
    manager.execute.return_value = {
        "id": 7,
        "name": "example",
        "organization": 1,
        "new_organization": None,
        "user": 7,
        "description": "Current description",
    }
    references = {
        ("organizations", "name", "Default"): 1,
        ("organizations", "name", "Engineering"): 2,
        ("users", "username", "owner"): 7,
        ("users", "username", "new-owner"): 8,
    }
    manager.lookup_resource_id.side_effect = lambda *reference: references[reference]
    resource_data = {"name": "example", **options}
    prepared = {
        "result": {},
        "argspec": {"argument_spec": {key: {"type": "str"} for key in ("name", "organization", "new_organization", "user", "description")}},
        "validated_params": {**resource_data, "state": "present"},
        "resource_data": resource_data,
        "write_only_data": {},
        "manager": manager,
    }

    with patch.object(action, "_prepare_action", return_value=prepared):
        result = action.run(task_vars={})

    assert (result["failed"], result["changed"]) == (False, changed)
    manager.execute.assert_called_once_with(operation="find", module_name="application", ansible_data={"name": "example", **options})


if __name__ == "__main__":
    unittest.main()
