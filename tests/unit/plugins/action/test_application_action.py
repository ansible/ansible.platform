"""Tests for application action results and change detection."""

import unittest
from unittest.mock import MagicMock, patch

import pytest
from ansible_collections.ansible.platform.plugins.action.application import ActionModule
from ansible_collections.ansible.platform.plugins.plugin_utils.api.gateway.v1.application import resolve_application_references
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import APIError, ResourceNotFoundError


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


def _run_check_mode(manager, options, *, stored_fields=None):
    action = ActionModule.__new__(ActionModule)
    action._task = MagicMock(check_mode=True)
    action._display = MagicMock(verbosity=0)
    action._client = manager
    manager.execute.return_value = {
        "id": 7,
        "name": "example",
        "organization": 1,
        "new_organization": None,
        "user": 7,
        "description": "Current description",
        **(stored_fields or {}),
    }
    argument_spec = {key: {"type": "str"} for key in ("name", "organization", "new_organization", "user", "description")}
    argument_spec.update({field: {"type": "list", "elements": "str"} for field in ("redirect_uris", "post_logout_redirect_uris")})
    resource_data = {"name": "example", **options}
    prepared = {
        "result": {},
        "argspec": {"argument_spec": argument_spec},
        "validated_params": {**resource_data, "state": "present"},
        "resource_data": resource_data,
        "write_only_data": {},
        "manager": manager,
    }

    with patch.object(action, "_prepare_action", return_value=prepared):
        return action.run(task_vars={})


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
    manager = MagicMock()
    references = {
        ("organizations", "name", "Default"): 1,
        ("organizations", "name", "Engineering"): 2,
        ("users", "username", "owner"): 7,
        ("users", "username", "new-owner"): 8,
    }
    manager.lookup_resource_id.side_effect = lambda *reference: references[reference]

    result = _run_check_mode(manager, options)

    assert (result["failed"], result["changed"]) == (False, changed)
    manager.execute.assert_called_once_with(operation="find", module_name="application", ansible_data={"name": "example", **options})


@pytest.mark.parametrize("field", ["redirect_uris", "post_logout_redirect_uris"])
@pytest.mark.parametrize(
    ("desired", "stored", "changed"),
    [
        pytest.param(
            ["https://one.example/?scope=read,write", "https://two.example/"],
            "https://one.example/?scope=read,write https://two.example/",
            False,
            id="matching_list",
        ),
        pytest.param(["https://one.example/ https://two.example/"], "https://one.example/ https://two.example/", False, id="space_separated_input"),
        pytest.param([], "", False, id="already_empty"),
        pytest.param([], "https://one.example/", True, id="clear_existing_uris"),
        pytest.param(["https://two.example/"], "https://one.example/", True, id="different_uri"),
        pytest.param(["https://two.example/", "https://one.example/"], "https://one.example/ https://two.example/", True, id="different_order"),
    ],
)
def test_check_mode_compares_application_uri_lists(field, desired, stored, changed):
    manager = MagicMock()
    options = {"organization": "1", field: desired}

    result = _run_check_mode(manager, options, stored_fields={field: stored})

    assert (result["failed"], result["changed"]) == (False, changed)
    manager.execute.assert_called_once_with(operation="find", module_name="application", ansible_data={"name": "example", **options})


@pytest.mark.parametrize("status_code", [404, 503])
def test_check_mode_surfaces_failed_reference_request(status_code):
    manager = MagicMock()
    manager.lookup_resource_id.side_effect = APIError(f"HTTP {status_code}", status_code=status_code)

    result = _run_check_mode(manager, {"organization": "1", "user": "owner"})

    assert result == {"failed": True, "msg": f"Could not resolve users username='owner': HTTP {status_code}"}


@pytest.mark.parametrize("lookup_error", [None, ResourceNotFoundError("Reference not found")], ids=["no_id", "empty_result"])
def test_unmatched_application_references_use_fallback(lookup_error):
    manager = MagicMock()
    manager.lookup_resource_id.return_value = None
    manager.lookup_resource_id.side_effect = lookup_error

    assert resolve_application_references("Missing org", "missing-user", manager) == {"organization": "Missing org", "user": None}


if __name__ == "__main__":
    unittest.main()
