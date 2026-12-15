# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Tests for controller_project v2 transform mixin round-trips."""

from __future__ import absolute_import, division, print_function

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call

_COLLECTIONS_PARENT = str(Path(__file__).resolve().parent.parent.parent.parent.parent.parent.parent)
if _COLLECTIONS_PARENT not in sys.path:
    sys.path.insert(0, _COLLECTIONS_PARENT)

from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.controller_project import AnsibleControllerProject  # noqa: E402
from ansible_collections.ansible.platform.plugins.plugin_utils.api.controller.v2.controller_project import ControllerProjectTransformMixin_v2  # noqa: E402
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.exceptions import ResourceNotFoundError  # noqa: E402
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.types import build_endpoint_request  # noqa: E402


class TestControllerProjectTransform(unittest.TestCase):
    """Ansible <-> API round-trip tests for controller_project."""

    def test_create_includes_all_fields(self):
        ansible = AnsibleControllerProject(
            name="My Project",
            organization="1",
            description="Test project",
            scm_type="git",
            scm_url="https://github.com/test/repo.git",
            scm_branch="main",
            credential="5",
            scm_clean=True,
            allow_override=False,
            timeout=300,
        )
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create"})
        self.assertEqual(api.name, "My Project")
        self.assertEqual(api.organization, 1)
        self.assertEqual(api.scm_type, "git")
        self.assertEqual(api.scm_url, "https://github.com/test/repo.git")
        self.assertEqual(api.scm_branch, "main")
        self.assertEqual(api.credential, 5)
        self.assertIs(api.scm_clean, True)
        self.assertIs(api.allow_override, False)
        self.assertEqual(api.timeout, 300)

    def test_create_omits_unset_fields(self):
        ansible = AnsibleControllerProject(name="minimal")
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create"})
        self.assertEqual(api.name, "minimal")
        self.assertIsNone(api.organization)
        self.assertIsNone(api.scm_type)
        self.assertIsNone(api.credential)

    def test_galaxy_update_on_launch_in_create_and_update_payloads(self):
        transform = ControllerProjectTransformMixin_v2
        operations = transform.get_endpoint_operations()
        for operation in ("create", "update"):
            for enabled in (True, False, None):
                with self.subTest(operation=operation, enabled=enabled):
                    project = AnsibleControllerProject(name="proj", galaxy_update_on_launch=enabled)
                    api_data = transform.from_ansible_data(project, {"operation": operation})
                    _request_path, payload = build_endpoint_request(operations[operation], api_data, path_values={"id": 42})
                    if enabled is None:
                        self.assertNotIn("galaxy_update_on_launch", payload)
                    else:
                        self.assertIs(payload["galaxy_update_on_launch"], enabled)

    def test_galaxy_update_on_launch_readback(self):
        for api_fields, expected in (
            ({"galaxy_update_on_launch": True}, True),
            ({"galaxy_update_on_launch": False}, False),
            ({}, None),
        ):
            with self.subTest(api_fields=api_fields):
                project = ControllerProjectTransformMixin_v2.from_api({"name": "proj", **api_fields}, {})
                self.assertIs(project.galaxy_update_on_launch, expected)

    def test_org_lookup_uses_controller_service(self):
        mock_manager = MagicMock()
        mock_manager.lookup_resource_id.return_value = 42
        context = {"operation": "create", "manager": mock_manager}
        ansible = AnsibleControllerProject(name="proj", organization="Default")
        ControllerProjectTransformMixin_v2.from_ansible_data(ansible, context)
        mock_manager.lookup_resource_id.assert_any_call("organizations", "name", "Default", service="controller")

    def test_credential_lookup_uses_controller_service(self):
        mock_manager = MagicMock()
        mock_manager.lookup_resource_id.return_value = 10
        context = {"operation": "create", "manager": mock_manager}
        ansible = AnsibleControllerProject(name="proj", credential="My Cred")
        ControllerProjectTransformMixin_v2.from_ansible_data(ansible, context)
        mock_manager.lookup_resource_id.assert_any_call("credentials", "name", "My Cred", service="controller")

    def test_project_organization_credential_takes_precedence(self):
        manager = MagicMock()
        manager.lookup_resource_id.return_value = 10
        ansible = AnsibleControllerProject(name="proj", organization="1", credential="My Cred")

        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create", "manager": manager})

        self.assertEqual(api.credential, 10)
        manager.lookup_resource_id.assert_called_once_with("credentials", "name", "My Cred", service="controller", extra_query_params={"organization": 1})

    def test_project_credential_scope_miss_filters_global_credentials(self):
        manager = MagicMock()

        def lookup_credential(*args, extra_query_params=None, **kwargs):
            if extra_query_params == {"organization": 1}:
                raise ResourceNotFoundError("Credential not found in project organization")
            if extra_query_params == {"organization__isnull": True}:
                return 20
            raise ValueError("Global and other-organization credentials matched the same name")

        manager.lookup_resource_id.side_effect = lookup_credential
        ansible = AnsibleControllerProject(name="proj", organization="1", credential="My Cred")

        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create", "manager": manager})

        self.assertEqual(api.credential, 20)
        self.assertEqual(
            manager.mock_calls,
            [
                call.lookup_resource_id("credentials", "name", "My Cred", service="controller", extra_query_params={"organization": 1}),
                call.lookup_resource_id("credentials", "name", "My Cred", service="controller", extra_query_params={"organization__isnull": True}),
            ],
        )

    def test_unscoped_project_credential_miss_does_not_retry(self):
        manager = MagicMock()
        manager.lookup_resource_id.side_effect = ResourceNotFoundError("Credential not found")
        ansible = AnsibleControllerProject(name="proj", credential="My Cred")

        with self.assertRaises(ResourceNotFoundError):
            ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create", "manager": manager})

        manager.lookup_resource_id.assert_called_once_with("credentials", "name", "My Cred", service="controller")

    def test_default_environment_lookup_uses_controller_service(self):
        mock_manager = MagicMock()
        mock_manager.lookup_resource_id.return_value = 20
        context = {"operation": "create", "manager": mock_manager}
        ansible = AnsibleControllerProject(name="proj", default_environment="My EE")
        ControllerProjectTransformMixin_v2.from_ansible_data(ansible, context)
        mock_manager.lookup_resource_id.assert_any_call("execution_environments", "name", "My EE", service="controller")

    def test_signature_validation_credential_lookup(self):
        mock_manager = MagicMock()
        mock_manager.lookup_resource_id.return_value = 30
        context = {"operation": "create", "manager": mock_manager}
        ansible = AnsibleControllerProject(name="proj", signature_validation_credential="Sig Cred")
        ControllerProjectTransformMixin_v2.from_ansible_data(ansible, context)
        mock_manager.lookup_resource_id.assert_any_call("credentials", "name", "Sig Cred", service="controller")

    def test_scm_type_manual_sent_as_empty_string(self):
        """Controller uses '' for manual projects, not 'manual'."""
        ansible = AnsibleControllerProject(name="proj", scm_type="manual")
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create"})
        self.assertEqual(api.scm_type, "")

    def test_scm_type_git_passed_through(self):
        ansible = AnsibleControllerProject(name="proj", scm_type="git")
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create"})
        self.assertEqual(api.scm_type, "git")

    def test_from_api_empty_scm_type_returns_manual(self):
        """API returns '' for manual projects; model should store 'manual'."""
        ansible = ControllerProjectTransformMixin_v2.from_api({"name": "proj", "scm_type": ""}, {})
        self.assertEqual(ansible.scm_type, "manual")

    def test_scm_type_manual_idempotent(self):
        """Task with scm_type=manual should match API's '' after round-trip."""
        ansible_task = AnsibleControllerProject(name="proj", scm_type="manual")
        ControllerProjectTransformMixin_v2.from_ansible_data(ansible_task, {"operation": "create"})
        ansible_from_api = ControllerProjectTransformMixin_v2.from_api({"name": "proj", "scm_type": ""}, {})
        self.assertEqual(ansible_task.scm_type, ansible_from_api.scm_type)

    def test_update_with_new_name(self):
        ansible = AnsibleControllerProject(name="old", new_name="new")
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "update"})
        self.assertEqual(api.name, "new")

    def test_update_without_new_name_echoes(self):
        ansible = AnsibleControllerProject(name="keep")
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "update"})
        self.assertEqual(api.name, "keep")

    def test_from_api_preserves_sync_metadata(self):
        ansible = ControllerProjectTransformMixin_v2.from_api(
            {
                "name": "proj",
                "scm_revision": "abc123",
                "summary_fields": {"current_update": {"id": 42}},
            },
            {},
        )
        self.assertEqual(ansible.scm_revision, "abc123")
        self.assertEqual(ansible.summary_fields, {"current_update": {"id": 42}})

    def test_from_api_returns_ansible_instance(self):
        api_data = {
            "id": 99,
            "name": "My Project",
            "description": "Test",
            "scm_type": "git",
            "scm_url": "https://github.com/test/repo.git",
            "scm_branch": "main",
            "credential": 5,
            "organization": 1,
            "default_environment": 10,
            "signature_validation_credential": None,
            "scm_clean": True,
            "allow_override": False,
            "timeout": 300,
        }
        ansible = ControllerProjectTransformMixin_v2.from_api(api_data, {})
        self.assertIsInstance(ansible, AnsibleControllerProject)
        self.assertEqual(ansible.id, 99)
        self.assertEqual(ansible.name, "My Project")
        # Without manager, FK IDs returned as strings
        self.assertEqual(ansible.organization, "1")
        self.assertEqual(ansible.credential, "5")
        self.assertEqual(ansible.default_environment, "10")
        self.assertIsNone(ansible.signature_validation_credential)

    def test_from_api_resolves_org_name(self):
        mock_manager = MagicMock()
        mock_manager.lookup_organization_names.return_value = ["Default"]
        mock_manager.search_api.return_value = {"results": []}
        ansible = ControllerProjectTransformMixin_v2.from_api({"name": "proj", "organization": 1, "credential": None}, {"manager": mock_manager})
        mock_manager.lookup_organization_names.assert_called_once_with([1], service="controller")
        self.assertEqual(ansible.organization, "Default")

    def test_from_api_resolves_credential_name(self):
        mock_manager = MagicMock()
        mock_manager.lookup_organization_names.return_value = []
        mock_manager.search_api.return_value = {"results": [{"name": "Machine", "id": 5}]}
        ansible = ControllerProjectTransformMixin_v2.from_api({"name": "proj", "credential": 5}, {"manager": mock_manager})
        self.assertEqual(ansible.credential, "Machine")

    def test_from_api_resolves_default_environment_name(self):
        mock_manager = MagicMock()
        mock_manager.lookup_organization_names.return_value = []
        mock_manager.search_api.return_value = {"results": [{"name": "Default EE", "id": 10}]}
        ansible = ControllerProjectTransformMixin_v2.from_api({"name": "proj", "default_environment": 10}, {"manager": mock_manager})
        self.assertEqual(ansible.default_environment, "Default EE")

    def test_from_api_handles_missing_fields(self):
        ansible = ControllerProjectTransformMixin_v2.from_api({"name": "bare"}, {})
        self.assertEqual(ansible.name, "bare")
        self.assertIsNone(ansible.scm_type)
        self.assertIsNone(ansible.credential)
        self.assertIsNone(ansible.id)

    def test_get_find_list_query_params_with_org(self):
        ansible = AnsibleControllerProject(name="proj", organization="1")
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create"})
        params = ControllerProjectTransformMixin_v2.get_find_list_query_params(api)
        self.assertEqual(params, {"organization": 1})

    def test_get_find_list_query_params_without_org(self):
        from ansible_collections.ansible.platform.plugins.plugin_utils.api.controller.v2.controller_project import APIControllerProject_v2

        api = APIControllerProject_v2(name="proj")
        params = ControllerProjectTransformMixin_v2.get_find_list_query_params(api)
        self.assertEqual(params, {})

    def test_fk_idempotency_name_vs_resolved_name(self):
        """Task name and from_api resolved name should match for idempotent comparison."""
        mock_manager = MagicMock()
        mock_manager.lookup_organization_names.return_value = ["Default"]
        mock_manager.search_api.return_value = {"results": [{"name": "My Cred", "id": 5}]}
        ansible_from_api = ControllerProjectTransformMixin_v2.from_api({"name": "proj", "organization": 1, "credential": 5}, {"manager": mock_manager})
        self.assertEqual(ansible_from_api.credential, "My Cred")
        self.assertEqual(ansible_from_api.organization, "Default")

    def test_endpoint_operations_use_controller_paths(self):
        ops = ControllerProjectTransformMixin_v2.get_endpoint_operations()
        for op_name, op in ops.items():
            self.assertTrue(
                op.path.startswith("/api/controller/v2/projects"),
                f"{op_name} path should start with /api/controller/v2/projects, got {op.path}",
            )

    def test_lookup_field_is_name(self):
        self.assertEqual(ControllerProjectTransformMixin_v2.get_lookup_field(), "name")

    def test_id_passthrough_for_update(self):
        ansible = AnsibleControllerProject(name="proj", id=99)
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "update"})
        self.assertEqual(api.id, 99)

    def test_fk_id_skips_lookup(self):
        ansible = AnsibleControllerProject(name="proj", organization="42", credential="10")
        api = ControllerProjectTransformMixin_v2.from_ansible_data(ansible, {"operation": "create"})
        self.assertEqual(api.organization, 42)
        self.assertEqual(api.credential, 10)


if __name__ == "__main__":
    unittest.main()
