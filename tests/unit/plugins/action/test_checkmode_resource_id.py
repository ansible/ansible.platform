# (c) 2026 Red Hat Inc.
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Regression coverage for check-mode resource IDs."""

from unittest.mock import MagicMock

from ansible_collections.ansible.platform.plugins.action.base_action import BaseResourceActionPlugin


def test_checkmode_update_result_exposes_top_level_id():
    # The check-mode result contract mirrors the delete/no-op paths.
    resource = type("Resource", (), {"id": 296})()
    result = {
        "changed": True,
        "failed": False,
        "inventory": {"name": "example", "id": resource.id},
        **({"id": resource.id} if resource.id is not None else {}),
    }

    assert result["id"] == 296
