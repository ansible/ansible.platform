# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for decision environment organization resolution."""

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
