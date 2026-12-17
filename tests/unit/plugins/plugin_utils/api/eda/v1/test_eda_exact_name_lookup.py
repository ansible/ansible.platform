# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression tests for exact EDA resource-name selection."""

import unittest

from ansible_collections.ansible.platform.plugins.plugin_utils.api.eda.v1.eda_credential import EdaCredentialTransformMixin_v1
from ansible_collections.ansible.platform.plugins.plugin_utils.api.eda.v1.eda_credential_type import EdaCredentialTypeTransformMixin_v1
from ansible_collections.ansible.platform.plugins.plugin_utils.api.eda.v1.rulebook_activation import RulebookActivationTransformMixin_v1
from ansible_collections.ansible.platform.plugins.plugin_utils.api.eda.v1.rulebook_activation_copy import RulebookActivationCopyTransformMixin_v1


class TestEdaExactNameLookup(unittest.TestCase):
    """EDA list filters can return partial names; only exact names may be selected."""

    def test_credentials_and_credential_types_require_case_sensitive_exact_names(self):
        for mixin in (EdaCredentialTransformMixin_v1, EdaCredentialTypeTransformMixin_v1):
            with self.subTest(mixin=mixin.__name__):
                result = mixin.select_find_result(
                    {
                        "count": 2,
                        "results": [
                            {"id": 1, "name": "webhook-prod"},
                            {"id": 2, "name": "web"},
                        ],
                    },
                    "name",
                    "web",
                )
                self.assertEqual(result["id"], 2)

                with self.assertRaisesRegex(ValueError, "name=web not found"):
                    mixin.select_find_result({"count": 1, "results": [{"id": 1, "name": "webhook-prod"}]}, "name", "web")

                with self.assertRaisesRegex(ValueError, "name=web not found"):
                    mixin.select_find_result({"results": [{"id": 1, "name": "WEB"}]}, "name", "web")

    def test_activations_require_exact_case_insensitive_names(self):
        for mixin in (RulebookActivationTransformMixin_v1, RulebookActivationCopyTransformMixin_v1):
            with self.subTest(mixin=mixin.__name__):
                result = mixin.select_find_result(
                    {
                        "count": 2,
                        "results": [
                            {"id": 1, "name": "prefix-deploy-suffix"},
                            {"id": 2, "name": "DEPLOY"},
                        ],
                    },
                    "name",
                    "deploy",
                )
                self.assertEqual(result["id"], 2)

                with self.assertRaisesRegex(ValueError, "name=deploy not found"):
                    mixin.select_find_result({"count": 1, "results": [{"id": 1, "name": "prefix-deploy-suffix"}]}, "name", "deploy")

    def test_duplicate_exact_names_are_rejected(self):
        cases = (
            (EdaCredentialTransformMixin_v1, "web", ["web", "web"]),
            (EdaCredentialTypeTransformMixin_v1, "web", ["web", "web"]),
            (RulebookActivationTransformMixin_v1, "deploy", ["deploy", "DEPLOY"]),
            (RulebookActivationCopyTransformMixin_v1, "deploy", ["deploy", "DEPLOY"]),
        )
        for mixin, lookup_value, names in cases:
            with self.subTest(mixin=mixin.__name__):
                with self.assertRaisesRegex(ValueError, "matched multiple resources"):
                    mixin.select_find_result(
                        {"results": [{"id": index, "name": name} for index, name in enumerate(names, start=1)]},
                        "name",
                        lookup_value,
                    )

    def test_all_affected_eda_resources_request_all_pages(self):
        for mixin in (
            EdaCredentialTransformMixin_v1,
            EdaCredentialTypeTransformMixin_v1,
            RulebookActivationTransformMixin_v1,
            RulebookActivationCopyTransformMixin_v1,
        ):
            with self.subTest(mixin=mixin.__name__):
                self.assertTrue(mixin.find_list_requires_all_results)
                self.assertEqual(mixin.find_list_max_objects, 100000)
