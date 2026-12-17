# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Tests for alias resolution in extract_gateway_config.

Covers the aap_* primary names and all documented aliases for every connection
parameter.  Previously only gateway_* names were resolved from task_args;
aap_validate_certs / validate_certs / aap_hostname / etc. were silently ignored
when passed as task parameters.
"""

from __future__ import absolute_import, division, print_function

import sys
import unittest
from pathlib import Path

import pytest

_COLLECTIONS_PARENT = str(Path(__file__).resolve().parent.parent.parent.parent.parent.parent.parent)
if _COLLECTIONS_PARENT not in sys.path:
    sys.path.insert(0, _COLLECTIONS_PARENT)

from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import (  # noqa: E402
    extract_gateway_config,
)

# Minimal task args used as a base in every test
_BASE = {
    "gateway_hostname": "https://gw.example",
    "gateway_username": "admin",
    "gateway_password": "secret",
}


class TestValidateCertsAliases(unittest.TestCase):
    """validate_certs / gateway_validate_certs / aap_validate_certs aliases.

    The value False MUST be honoured.  'or'-chaining silently drops False,
    so this must use 'in' checks — the core of the bug being fixed.
    """

    def test_validate_certs_false_is_honoured(self):
        """Bug reproduction: validate_certs: false was silently ignored before the fix."""
        cfg = extract_gateway_config(
            task_args={**_BASE, "validate_certs": False},
            host_vars={},
        )
        self.assertFalse(cfg.verify_ssl, "validate_certs: false must disable SSL verification")

    def test_gateway_validate_certs_false_is_honoured(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "gateway_validate_certs": False},
            host_vars={},
        )
        self.assertFalse(cfg.verify_ssl)

    def test_aap_validate_certs_false_is_honoured(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_validate_certs": False},
            host_vars={},
        )
        self.assertFalse(cfg.verify_ssl)

    def test_validate_certs_true_is_honoured(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "validate_certs": True},
            host_vars={},
        )
        self.assertTrue(cfg.verify_ssl)

    def test_default_is_true_when_not_set(self):
        cfg = extract_gateway_config(task_args=dict(_BASE), host_vars={})
        self.assertTrue(cfg.verify_ssl)

    def test_task_args_override_host_vars(self):
        """task_args must win over host_vars regardless of which alias is used."""
        cfg = extract_gateway_config(
            task_args={**_BASE, "validate_certs": False},
            host_vars={"gateway_validate_certs": True},
        )
        self.assertFalse(cfg.verify_ssl)

    def test_host_vars_alias_used_when_not_in_task_args(self):
        cfg = extract_gateway_config(
            task_args=dict(_BASE),
            host_vars={"validate_certs": False},
        )
        self.assertFalse(cfg.verify_ssl)

    def test_aap_validate_certs_takes_priority_over_gateway_validate_certs(self):
        """aap_validate_certs is the primary name; it wins over gateway_validate_certs."""
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_validate_certs": False, "gateway_validate_certs": True},
            host_vars={},
        )
        self.assertFalse(cfg.verify_ssl)


class TestHostnameAliases(unittest.TestCase):
    """aap_hostname / gateway_hostname / gateway_url aliases."""

    def test_aap_hostname_used_as_task_arg(self):
        cfg = extract_gateway_config(
            task_args={"aap_hostname": "https://aap.example", "gateway_username": "a", "gateway_password": "b"},
            host_vars={},
        )
        self.assertEqual(cfg.base_url, "https://aap.example")

    def test_gateway_hostname_still_works(self):
        cfg = extract_gateway_config(task_args=dict(_BASE), host_vars={})
        self.assertEqual(cfg.base_url, "https://gw.example")

    def test_aap_hostname_takes_priority_over_gateway_hostname(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_hostname": "https://aap.example"},
            host_vars={},
        )
        self.assertEqual(cfg.base_url, "https://aap.example")


class TestCredentialAliases(unittest.TestCase):
    """aap_username / aap_password / aap_token aliases in task_args."""

    def test_aap_username_used_as_task_arg(self):
        cfg = extract_gateway_config(
            task_args={"gateway_hostname": "https://gw.example", "aap_username": "newuser", "gateway_password": "s"},
            host_vars={},
        )
        self.assertEqual(cfg.username, "newuser")

    def test_aap_password_used_as_task_arg(self):
        cfg = extract_gateway_config(
            task_args={"gateway_hostname": "https://gw.example", "gateway_username": "admin", "aap_password": "newpass"},
            host_vars={},
        )
        self.assertEqual(cfg.password, "newpass")

    def test_aap_token_used_as_task_arg(self):
        cfg = extract_gateway_config(
            task_args={"gateway_hostname": "https://gw.example", "aap_token": "mytoken123"},
            host_vars={},
        )
        self.assertEqual(cfg.oauth_token, "mytoken123")

    def test_gateway_token_still_works(self):
        cfg = extract_gateway_config(
            task_args={"gateway_hostname": "https://gw.example", "gateway_token": "legacytoken"},
            host_vars={},
        )
        self.assertEqual(cfg.oauth_token, "legacytoken")


class TestRequestTimeoutAliases(unittest.TestCase):
    """aap_request_timeout / gateway_request_timeout / request_timeout aliases."""

    def test_aap_request_timeout_used_as_task_arg(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_request_timeout": 30.0},
            host_vars={},
        )
        self.assertEqual(cfg.request_timeout, 30.0)

    def test_request_timeout_alias(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "request_timeout": 45.0},
            host_vars={},
        )
        self.assertEqual(cfg.request_timeout, 45.0)

    def test_gateway_request_timeout_still_works(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "gateway_request_timeout": 20.0},
            host_vars={},
        )
        self.assertEqual(cfg.request_timeout, 20.0)

    def test_default_timeout_is_10(self):
        cfg = extract_gateway_config(task_args=dict(_BASE), host_vars={})
        self.assertEqual(cfg.request_timeout, 10.0)


class TestCaBundleAliases(unittest.TestCase):
    """aap_ca_bundle / gateway_ca_bundle / ansible_platform_ca_bundle aliases."""

    def test_aap_ca_bundle_from_task_args(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_ca_bundle": "/tmp/custom-ca.pem"},
            host_vars={},
        )
        self.assertEqual(cfg.ca_bundle, "/tmp/custom-ca.pem")

    def test_gateway_ca_bundle_alias(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "gateway_ca_bundle": "/tmp/gateway-ca.pem"},
            host_vars={},
        )
        self.assertEqual(cfg.ca_bundle, "/tmp/gateway-ca.pem")

    def test_ansible_platform_ca_bundle_alias(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "ansible_platform_ca_bundle": "/tmp/platform-ca.pem"},
            host_vars={},
        )
        self.assertEqual(cfg.ca_bundle, "/tmp/platform-ca.pem")

    def test_task_args_override_host_vars(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_ca_bundle": "/tmp/task-ca.pem"},
            host_vars={"gateway_ca_bundle": "/tmp/host-ca.pem"},
        )
        self.assertEqual(cfg.ca_bundle, "/tmp/task-ca.pem")

    def test_host_vars_used_when_not_in_task_args(self):
        cfg = extract_gateway_config(
            task_args=dict(_BASE),
            host_vars={"aap_ca_bundle": "/tmp/inventory-ca.pem"},
        )
        self.assertEqual(cfg.ca_bundle, "/tmp/inventory-ca.pem")

    def test_aap_ca_bundle_takes_priority_over_aliases(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_ca_bundle": "/tmp/primary.pem", "gateway_ca_bundle": "/tmp/legacy.pem"},
            host_vars={},
        )
        self.assertEqual(cfg.ca_bundle, "/tmp/primary.pem")

    def test_default_is_none_when_not_set(self):
        cfg = extract_gateway_config(task_args=dict(_BASE), host_vars={})
        self.assertIsNone(cfg.ca_bundle)

    def test_requests_verify_uses_ca_bundle_when_verify_enabled(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_ca_bundle": "/tmp/custom-ca.pem", "aap_validate_certs": True},
            host_vars={},
        )
        self.assertEqual(cfg.requests_verify, "/tmp/custom-ca.pem")

    def test_requests_verify_false_when_validate_certs_disabled(self):
        cfg = extract_gateway_config(
            task_args={**_BASE, "aap_ca_bundle": "/tmp/custom-ca.pem", "aap_validate_certs": False},
            host_vars={},
        )
        self.assertFalse(cfg.requests_verify)


@pytest.mark.parametrize(
    ("task_args", "host_vars", "environment", "expected"),
    [
        ({"max_retries": 0}, {"aap_max_retries": 4}, {"AAP_MAX_RETRIES": "6"}, (0, None)),
        ({"aap_retry_backoff_factor": 3, "retry_backoff_factor": 4}, {}, {"AAP_RETRY_BACKOFF_FACTOR": "5"}, (None, 3)),
        ({}, {"retry_backoff_factor": 4}, {"AAP_MAX_RETRIES": "6", "AAP_RETRY_BACKOFF_FACTOR": "5"}, (6, 4)),
        ({}, {}, {"AAP_RETRY_BACKOFF_FACTOR": "5"}, (None, 5)),
        ({}, {}, {}, (None, None)),
    ],
)
def test_retry_setting_precedence(task_args, host_vars, environment, expected):
    config = extract_gateway_config(task_args={**_BASE, **task_args}, host_vars=host_vars, environment=environment)
    assert (config.max_retries, config.retry_backoff_factor) == expected


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("aap_max_retries", -1),
        ("aap_max_retries", "1.5"),
        ("aap_max_retries", True),
        ("aap_retry_backoff_factor", 0),
        ("aap_retry_backoff_factor", -1),
    ],
)
def test_invalid_retry_setting(option, value):
    with pytest.raises(ValueError, match=option):
        extract_gateway_config(task_args={**_BASE, option: value})


if __name__ == "__main__":
    unittest.main()


def test_environment_credentials_take_precedence_over_fact_token():
    """A token-module fact (dict) must not replace complete env credentials."""
    cfg = extract_gateway_config(
        task_args={},
        host_vars={
            "aap_token": {"token": "read-only"},
            "ansible_facts": {"aap_token": {"token": "read-only"}},
        },
        environment={
            "AAP_HOSTNAME": "https://gw.example",
            "AAP_USERNAME": "admin",
            "AAP_PASSWORD": "secret",
        },
    )
    assert cfg.username == "admin"
    assert cfg.password == "secret"
    assert cfg.oauth_token is None


def test_inventory_token_string_not_suppressed_by_env_credentials():
    """An intentional inventory token (plain string) must survive env credentials."""
    cfg = extract_gateway_config(
        task_args={},
        host_vars={"aap_token": "my-intentional-token"},
        environment={
            "AAP_HOSTNAME": "https://gw.example",
            "AAP_USERNAME": "dev",
            "AAP_PASSWORD": "oldpwd",
        },
    )
    assert cfg.oauth_token == "my-intentional-token"


def test_partial_env_credentials_do_not_suppress_token():
    """Username-only from env must not suppress a token fact."""
    cfg = extract_gateway_config(
        task_args={},
        host_vars={"aap_token": {"token": "valid"}, "ansible_facts": {"aap_token": {"token": "valid"}}},
        environment={
            "AAP_HOSTNAME": "https://gw.example",
            "AAP_USERNAME": "admin",
        },
    )
    assert cfg.oauth_token == "valid"


def test_explicit_credentials_require_complete_pair():
    """Username-only in inventory must not suppress a token."""
    cfg = extract_gateway_config(
        task_args={},
        host_vars={"aap_username": "admin", "aap_token": "fallback-token"},
        environment={"AAP_HOSTNAME": "https://gw.example"},
    )
    assert cfg.oauth_token == "fallback-token"


@pytest.mark.parametrize(
    "host_vars",
    [
        {"aap_token": {"token": "inventory-token"}},
        {
            "aap_token": {"token": "inventory-token"},
            "ansible_facts": {"aap_token": {"token": "older-fact"}},
        },
    ],
    ids=("inventory-dict-only", "inventory-dict-overrides-different-fact"),
)
def test_inventory_token_dict_keeps_precedence_over_env_credentials(host_vars):
    cfg = extract_gateway_config(
        task_args={},
        host_vars=host_vars,
        environment={
            "AAP_HOSTNAME": "https://gw.example",
            "AAP_USERNAME": "admin",
            "AAP_PASSWORD": "secret",
        },
    )

    assert cfg.oauth_token == "inventory-token"


@pytest.mark.parametrize(
    ("task_args", "host_vars"),
    [
        (
            {"aap_username": "writer"},
            {"aap_token": {"token": "read-only"}, "ansible_facts": {"aap_token": {"token": "read-only"}}},
        ),
        (
            {},
            {
                "aap_username": "writer",
                "aap_token": {"token": "read-only"},
                "ansible_facts": {"aap_token": {"token": "read-only"}},
            },
        ),
    ],
)
def test_environment_password_completes_explicit_username_before_token_fact_fallback(task_args, host_vars):
    """A resolved credential pair must prevent a token fact from overriding it."""
    cfg = extract_gateway_config(
        task_args=task_args,
        host_vars=host_vars,
        environment={"AAP_HOSTNAME": "https://gw.example", "AAP_PASSWORD": "secret"},
    )

    assert cfg.username == "writer"
    assert cfg.password == "secret"
    assert cfg.oauth_token is None


@pytest.mark.parametrize(
    ("task_args", "host_vars"),
    [
        ({"aap_username": "task-admin", "aap_password": "task-secret"}, {}),
        ({}, {"aap_username": "inventory-admin", "aap_password": "inventory-secret"}),
    ],
)
def test_complete_explicit_credentials_suppress_env_token(task_args, host_vars):
    cfg = extract_gateway_config(
        task_args=task_args,
        host_vars=host_vars,
        environment={"AAP_HOSTNAME": "https://gw.example", "AAP_TOKEN": "env-token"},
    )

    assert cfg.oauth_token is None
