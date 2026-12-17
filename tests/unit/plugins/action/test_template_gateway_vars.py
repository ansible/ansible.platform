# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for templated connection variables."""

from unittest.mock import MagicMock

from ansible import template as ansible_template
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin


def _trust_template_if_supported(value):
    """Mark test templates trusted on ansible-core versions that require it."""
    trust_as_template = getattr(ansible_template, "trust_as_template", None)
    if trust_as_template is not None:
        return trust_as_template(value)
    return value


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


def test_delegated_gateway_template_uses_and_restores_delegated_variables():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action._templar = Templar(
        loader=DataLoader(),
        variables={"gateway_endpoint": "https://gateway-a.example"},
    )
    action._display = MagicMock()
    original_variables = action._templar.available_variables
    delegated_variables = {"gateway_endpoint": "https://gateway-b.example"}

    result = action._template_gateway_task_vars(
        {"aap_hostname": _trust_template_if_supported("{{ gateway_endpoint }}")},
        template_vars=delegated_variables,
    )

    assert result["aap_hostname"] == "https://gateway-b.example"
    assert action._templar.available_variables is original_variables
    assert action._templar.template(_trust_template_if_supported("{{ gateway_endpoint }}")) == "https://gateway-a.example"
