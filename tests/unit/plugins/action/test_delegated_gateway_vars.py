# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for delegated gateway connection settings."""

from unittest.mock import MagicMock

import pytest
from ansible.errors import AnsibleError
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


@pytest.fixture
def http_action():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._task = MagicMock(delegate_to=None, args={}, environment=[{"GATEWAY_HOSTNAME": "https://env-gateway.example"}])
    action._play_context = MagicMock(remote_addr=None)
    action._connection = MagicMock(transport="ansible.platform.http")
    action._connection.get_client.return_value = (MagicMock(), None)
    action._templar = MagicMock()
    action._templar.template.side_effect = lambda value: value
    action._display = MagicMock()
    return action


@pytest.mark.parametrize(
    "ansible_host",
    [
        "https://inventory-gateway.example",
        "https://env-gateway.example:8443/",
        "https://env-gateway.example/other",
    ],
)
def test_conflicting_http_inventory_url_does_not_fall_back_to_environment(http_action, ansible_host):
    with pytest.raises(AnsibleError, match="Set aap_hostname"):
        http_action._get_or_spawn_manager({"ansible_host": ansible_host})

    http_action._connection.get_client.assert_not_called()


def test_http_inventory_url_requires_a_gateway_setting_when_environment_is_missing(http_action):
    http_action._task.environment = [{"GATEWAY_HOSTNAME": "", "AAP_HOSTNAME": ""}]
    http_action._play_context.remote_addr = "https://inventory-gateway.example"

    with pytest.raises(AnsibleError, match="Set aap_hostname"):
        http_action._get_or_spawn_manager({"ansible_host": "{{ inventory_url }}"})

    http_action._connection.get_client.assert_not_called()


@pytest.mark.parametrize(
    ("args", "host_vars", "expected"),
    [
        ({}, {"ansible_host": "https://env-gateway.example/"}, "https://env-gateway.example"),
        ({}, {"ansible_host": "https://ENV-GATEWAY.EXAMPLE:443/"}, "https://env-gateway.example"),
        ({}, {"ansible_host": "ordinary-host"}, "https://env-gateway.example"),
        (
            {},
            {"ansible_host": "https://inventory-gateway.example", "gateway_hostname": "https://inventory-gateway.example"},
            "https://inventory-gateway.example",
        ),
        (
            {"aap_hostname": "https://task-gateway.example"},
            {"ansible_host": "https://inventory-gateway.example"},
            "https://task-gateway.example",
        ),
    ],
)
def test_http_gateway_honors_its_explicit_configuration(http_action, args, host_vars, expected):
    http_action._task.args = args

    http_action._get_or_spawn_manager(host_vars)

    assert http_action._connection.get_client.call_args.args[1].base_url == expected
