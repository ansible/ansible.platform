# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for delegated gateway connection settings."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin


def test_delegated_host_vars_replace_original_gateway_vars():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._task = MagicMock()
    action._task.delegate_to = "gateway_b"
    task_vars = {
        "inventory_hostname": "gateway_a",
        "aap_hostname": "https://gateway-a.example",
        "ansible_delegated_vars": {
            "gateway_b": {
                "aap_hostname": "https://gateway-b.example",
                "aap_username": "delegate-user",
                "aap_password": "delegate-pass",
            }
        },
    }

    effective = action._effective_gateway_task_vars(task_vars)

    assert effective["inventory_hostname"] == "gateway_b"
    assert effective["aap_hostname"] == "https://gateway-b.example"
    assert effective["aap_username"] == "delegate-user"
