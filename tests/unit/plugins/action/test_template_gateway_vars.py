# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for templated connection variables."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin


def test_gateway_variables_from_inventory_are_templated():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._templar = MagicMock()
    action._display = MagicMock()
    action._templar.template.side_effect = lambda value: {
        "{{ real_host }}": "https://gateway.example",
        "{{ real_user }}": "admin",
        "{{ real_password }}": "secret",
    }.get(value, value)

    result = action._template_gateway_task_vars(
        {
            "aap_hostname": "{{ real_host }}",
            "aap_username": "{{ real_user }}",
            "aap_password": "{{ real_password }}",
            "unrelated": "{{ untouched }}",
        }
    )

    assert result["aap_hostname"] == "https://gateway.example"
    assert result["aap_username"] == "admin"
    assert result["aap_password"] == "secret"
    assert result["unrelated"] == "{{ untouched }}"


def test_generic_ansible_vars_are_not_templated():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._templar = MagicMock()
    action._display = MagicMock()

    result = action._template_gateway_task_vars(
        {
            "ansible_host": "{{ should_stay }}",
            "ansible_user": "{{ should_stay }}",
            "ansible_password": "{{ should_stay }}",
        }
    )

    assert result["ansible_host"] == "{{ should_stay }}"
    assert result["ansible_user"] == "{{ should_stay }}"
    assert result["ansible_password"] == "{{ should_stay }}"
    action._templar.template.assert_not_called()


def test_template_failure_emits_warning():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._templar = MagicMock()
    action._display = MagicMock()
    action._templar.template.side_effect = Exception("undefined variable")

    result = action._template_gateway_task_vars({"aap_hostname": "{{ broken }}"})

    assert result["aap_hostname"] == "{{ broken }}"
    action._display.warning.assert_called_once()
