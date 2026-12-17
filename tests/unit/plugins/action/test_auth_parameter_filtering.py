# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for documented authentication parameters."""

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin


def test_idle_timeout_is_removed_from_resource_payload():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._AUTH_PARAMS = BaseResourceActionPlugin._AUTH_PARAMS
    validated = {"name": "Default", "persistent_manager_idle_timeout": 60}

    payload = {key: value for key, value in validated.items() if key not in action._AUTH_PARAMS}

    assert payload == {"name": "Default"}
