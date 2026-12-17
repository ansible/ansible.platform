# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for delegated gateway connection settings."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin
from ansible_collections.ansible.platform.plugins.plugin_utils.platform.config import extract_gateway_config


def test_delegated_host_vars_replace_original_gateway_aliases_and_credentials():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._task = MagicMock()
    action._task.delegate_to = "gateway_b"
    task_vars = {
        "inventory_hostname": "gateway_a",
        "aap_hostname": "https://gateway-a.example",
        "aap_username": "original-user",
        "gateway_password": "original-password",
        "ansible_delegated_vars": {
            "gateway_b": {
                "gateway_hostname": "https://gateway-b.example",
                "gateway_username": "delegate-user",
            }
        },
    }

    effective = action._effective_gateway_task_vars(task_vars)
    config = extract_gateway_config(task_args={}, host_vars=effective, environment={})

    assert effective["inventory_hostname"] == "gateway_b"
    assert config.base_url == "https://gateway-b.example"
    assert config.username == "delegate-user"
    assert config.password is None


def test_task_args_keep_precedence_over_delegated_host_vars():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._task = MagicMock()
    action._task.delegate_to = "gateway_b"
    effective = action._effective_gateway_task_vars(
        {
            "aap_hostname": "https://gateway-a.example",
            "ansible_delegated_vars": {"gateway_b": {"gateway_hostname": "https://gateway-b.example"}},
        }
    )

    config = extract_gateway_config(
        task_args={"aap_hostname": "https://task.example"},
        host_vars=effective,
        environment={},
    )

    assert config.base_url == "https://task.example"


def test_missing_delegated_mapping_preserves_original_task_vars():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._task = MagicMock()
    action._task.delegate_to = "gateway_b"
    task_vars = {"aap_hostname": "https://gateway-a.example"}

    assert action._effective_gateway_task_vars(task_vars) is task_vars
