# (c) 2026 Ansible Platform Collection Contributors

from __future__ import absolute_import, division, print_function

import unittest

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.settings_redaction import redact_gateway_settings, redact_settings


class TestSettingsRedaction(unittest.TestCase):
    def test_redacts_sensitive_values_and_preserves_encrypted_placeholder(self):
        settings = {
            "API_TOKEN": "clear-text-token",
            "CLIENT_SECRET": None,
            "EXISTING_PASSWORD": "$encrypted$",
            "MAX_RETRIES": 3,
        }

        self.assertEqual(
            redact_settings(settings),
            {
                "API_TOKEN": "$redacted$",
                "CLIENT_SECRET": None,
                "EXISTING_PASSWORD": "$encrypted$",
                "MAX_RETRIES": 3,
            },
        )

    def test_redacts_sensitive_values_in_nested_mappings_and_lists(self):
        settings = {
            "AUTH": {
                "CLIENT_SECRET": "nested-secret",
                "SCOPES": ["read", "write"],
            },
            "CREDENTIALS": [{"PRIVATE_KEY": "private-key", "NAME": "signer"}],
        }

        self.assertEqual(
            redact_settings(settings),
            {
                "AUTH": {"CLIENT_SECRET": "$redacted$", "SCOPES": ["read", "write"]},
                "CREDENTIALS": [{"PRIVATE_KEY": "$redacted$", "NAME": "signer"}],
            },
        )

    def test_gateway_redaction_preserves_documented_non_secret_settings(self):
        settings = {
            "gateway_token_name": "automation token",
            "gateway_access_token_expiration": 6000,
            "password_min_length": 12,
            "password_min_digits": 2,
            "jwt_private_key": "private-key",
        }

        self.assertEqual(
            redact_gateway_settings(settings),
            {
                "gateway_token_name": "automation token",
                "gateway_access_token_expiration": 6000,
                "password_min_length": 12,
                "password_min_digits": 2,
                "jwt_private_key": "$redacted$",
            },
        )


if __name__ == "__main__":
    unittest.main()
