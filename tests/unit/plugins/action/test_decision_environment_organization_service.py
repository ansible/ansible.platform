# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for decision environment organization resolution."""

from ansible_collections.ansible.platform.plugins.action.decision_environment import ActionModule
from ansible_collections.ansible.platform.plugins.plugin_utils.api.eda.v1.decision_environment import (
    DecisionEnvironmentTransformMixin_v1,
)


def test_decision_environment_organization_uses_eda_service():
    """Organization names must be resolved against EDA, not Gateway."""
    manager = type("Manager", (), {"lookup_resource_id": lambda self, *args, **kwargs: 7 if kwargs["service"] == "eda" else 8})()
    instance = type("DE", (), {"name": "de", "organization_name": "org", "credential": None})()

    result = DecisionEnvironmentTransformMixin_v1.from_ansible_data(
        instance,
        {"operation": "create", "manager": manager},
    )

    assert result.organization_id == 7


def test_reference_fields_use_eda_service():
    """_REFERENCE_FIELDS must specify 'eda' service for organization resolution."""
    org_entries = [entry for entry in ActionModule._REFERENCE_FIELDS if entry[0] == "organization_name"]
    assert len(org_entries) == 1
    field, endpoint, service = org_entries[0]
    assert field == "organization_name"
    assert endpoint == "organizations"
    assert service == "eda"
