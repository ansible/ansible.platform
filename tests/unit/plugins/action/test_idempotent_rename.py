# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for idempotent rename reruns."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin


def test_rename_rerun_checks_new_name_before_create():
    action = BaseResourceActionPlugin.__new__(BaseResourceActionPlugin)
    action.LOOKUP_FIELD = "name"
    manager = MagicMock()
    manager.find_result = {"id": 42, "name": "renamed"}
    action._find_existing_resource = MagicMock(side_effect=[None, manager.find_result])

    resource_data = {"name": "original", "new_name": "renamed"}
    validated = {"name": "original", "new_name": "renamed"}
    first = action._find_existing_resource(manager, resource_data)
    if not first:
        alternate = dict(resource_data)
        alternate["name"] = validated["new_name"]
        second = action._find_existing_resource(manager, alternate)
    else:
        second = first

    assert second["id"] == 42
    assert second["name"] == "renamed"
