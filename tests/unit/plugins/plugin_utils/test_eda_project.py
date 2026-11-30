# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Tests for the EDA project API transform."""

from __future__ import absolute_import, division, print_function

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

_COLLECTIONS_PARENT = str(Path(__file__).resolve().parent.parent.parent.parent.parent.parent.parent)
if _COLLECTIONS_PARENT not in sys.path:
    sys.path.insert(0, _COLLECTIONS_PARENT)

from ansible_collections.ansible.platform.plugins.plugin_utils.ansible_models.eda_project import AnsibleEdaProject  # noqa: E402
from ansible_collections.ansible.platform.plugins.plugin_utils.api.eda.v1.eda_project import EdaProjectTransformMixin_v1  # noqa: E402


class TestEdaProjectTransform(unittest.TestCase):
    """Verify EDA project API relationships are returned as names."""

    def test_from_ansible_data_resolves_organization_in_eda_service(self):
        manager = MagicMock()
        manager.cache = {}
        manager.lookup_resource_id.return_value = 901
        project = AnsibleEdaProject(name="project", organization_name="Default")

        api_data = EdaProjectTransformMixin_v1.from_ansible_data(project, {"manager": manager})

        self.assertEqual(api_data.organization_id, 901)
        manager.lookup_resource_id.assert_called_once_with("organizations", "name", "Default", service="eda", require_unique=True)
        manager.search_api.assert_called_once_with("config", service="eda")

    def test_from_ansible_data_maps_scm_options_and_signature_credential(self):
        manager = MagicMock()
        manager.cache = {"capability:eda:project_organization": True}
        manager.lookup_resource_id.side_effect = lambda endpoint, lookup_field, value, **kwargs: {
            "SCM Credential": 42,
            "Signing Credential": 43,
            "Default": 901,
        }[str(value)]
        project = AnsibleEdaProject(
            name="project",
            credential="SCM Credential",
            signature_validation_credential="Signing Credential",
            organization_name="Default",
            scm_refspec="+refs/heads/main:refs/remotes/origin/main",
            verify_ssl=False,
        )

        api_data = EdaProjectTransformMixin_v1.from_ansible_data(project, {"manager": manager})

        self.assertEqual(api_data.eda_credential_id, 42)
        self.assertEqual(api_data.signature_validation_credential_id, 43)
        self.assertEqual(api_data.organization_id, 901)
        self.assertEqual(api_data.scm_refspec, "+refs/heads/main:refs/remotes/origin/main")
        self.assertFalse(api_data.verify_ssl)

    def test_endpoint_operations_include_new_project_fields(self):
        operations = EdaProjectTransformMixin_v1.get_endpoint_operations()

        for operation in ("create", "update"):
            fields = operations[operation].fields
            self.assertIn("scm_refspec", fields)
            self.assertIn("verify_ssl", fields)
            self.assertIn("signature_validation_credential_id", fields)

    def test_from_api_hydrates_scm_options_and_signature_validation_credential(self):
        manager = MagicMock()
        manager.search_api.return_value = {"results": [{"id": 43, "name": "Signing Credential"}]}

        project = EdaProjectTransformMixin_v1.from_api(
            {
                "name": "project",
                "signature_validation_credential_id": 43,
                "scm_refspec": "+refs/heads/main:refs/remotes/origin/main",
                "verify_ssl": False,
            },
            {"manager": manager},
        )

        self.assertEqual(project.signature_validation_credential, "Signing Credential")
        self.assertEqual(project.signature_validation_credential_id, 43)
        self.assertEqual(project.scm_refspec, "+refs/heads/main:refs/remotes/origin/main")
        self.assertFalse(project.verify_ssl)

    def test_from_api_preserves_signing_credential_id_with_numeric_display_name(self):
        project = EdaProjectTransformMixin_v1.from_api({"name": "project", "signature_validation_credential": {"id": 37, "name": "36"}}, {"manager": None})

        self.assertEqual((project.signature_validation_credential, project.signature_validation_credential_id), ("36", 37))

    def test_from_ansible_data_omits_organization_when_eda_config_endpoint_is_missing(self):
        manager = MagicMock()
        manager.cache = {}
        manager.search_api.side_effect = ValueError("404 Not Found")
        project = AnsibleEdaProject(name="project", organization_name="Default")

        api_data = EdaProjectTransformMixin_v1.from_ansible_data(project, {"manager": manager})

        self.assertIsNone(api_data.organization_id)
        manager.search_api.assert_called_once_with("config", service="eda")
        manager.lookup_resource_id.assert_not_called()

    def test_project_find_list_does_not_send_unsupported_organization_filter(self):
        self.assertEqual(EdaProjectTransformMixin_v1.get_find_list_query_params({"organization_id": 901}), {})

    def test_project_find_uses_all_paginated_results(self):
        self.assertTrue(EdaProjectTransformMixin_v1.find_list_requires_all_results)
        self.assertEqual(EdaProjectTransformMixin_v1.find_list_max_objects, 100000)

    def test_select_find_result_prefers_exact_name_from_partial_matches(self):
        result = EdaProjectTransformMixin_v1.select_find_result(
            {
                "count": 2,
                "results": [
                    {"id": 1, "name": "my-project_test_partial"},
                    {"id": 2, "name": "my-project"},
                ],
            },
            "name",
            "my-project",
        )

        self.assertEqual(result["id"], 2)

    def test_select_find_result_rejects_missing_exact_name(self):
        with self.assertRaisesRegex(ValueError, "name=my-project not found"):
            EdaProjectTransformMixin_v1.select_find_result(
                {"count": 1, "results": [{"id": 1, "name": "my-project_test_partial"}]},
                "name",
                "my-project",
            )

    def test_from_api_hydrates_credential_and_organization_names(self):
        manager = MagicMock()
        manager.lookup_organization_names.return_value = ["Default"]
        manager.search_api.return_value = {"results": [{"id": 42, "name": "SCM Credential"}]}

        project = EdaProjectTransformMixin_v1.from_api(
            {"name": "project", "eda_credential_id": 42, "organization_id": 7},
            {"manager": manager},
        )

        self.assertIsInstance(project, AnsibleEdaProject)
        self.assertEqual(project.credential, "SCM Credential")
        self.assertEqual(project.organization_name, "Default")
        manager.lookup_organization_names.assert_called_once_with([7], service="eda")
        manager.search_api.assert_called_once_with(
            "/api/eda/v1/eda-credentials/",
            query_params={"id": 42},
            service="eda",
        )

    def test_from_api_falls_back_to_api_search_when_org_reverse_lookup_is_unavailable(self):
        manager = MagicMock()
        manager.lookup_organization_names.return_value = []
        manager.search_api.return_value = {"results": [{"id": 7, "name": "Default"}]}

        project = EdaProjectTransformMixin_v1.from_api({"name": "project", "organization_id": 7}, {"manager": manager})

        self.assertEqual(project.organization_name, "Default")
        manager.search_api.assert_called_once_with("/api/eda/v1/organizations/", query_params={"id": 7}, service="eda")


if __name__ == "__main__":
    unittest.main()
